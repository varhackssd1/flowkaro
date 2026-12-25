"""Sales-report automation for Indian small businesses.

Turns a messy sales sheet (CSV, or ``.xlsx`` when openpyxl is installed)
into clean records, a summary, pending-payment and alert lists, a terminal
report, and optionally a styled Excel workbook.

Design notes
------------
* Stdlib-first: CSV parsing needs nothing beyond the standard library.
  ``openpyxl`` is imported lazily, only for ``.xlsx`` input/output.
* Tolerant parsing: ``₹``/``Rs`` prefixes, comma-grouped numbers, extra
  spaces, case-insensitive headers, and the date formats Indian traders
  actually type (``DD-MM-YYYY``, ``DD/MM/YYYY``, ``YYYY-MM-DD``, ...).
* Nothing is silently dropped. Duplicate-looking rows are *flagged*, bad
  dates are kept with ``date=None`` and reported, and unparseable rows are
  returned in the ``errors`` list with their line number.

All example data shipped with FlowKaro is synthetic.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Optional, Sequence, Union

__all__ = [
    "SaleRecord",
    "format_inr",
    "parse_sales_csv",
    "parse_sales_xlsx",
    "read_sales",
    "summarise",
    "pending_payments",
    "alerts",
    "render_summary_text",
    "write_report_xlsx",
]

# ---------------------------------------------------------------------------
# Indian number formatting (use .gst's if that module is present)
# ---------------------------------------------------------------------------


def _format_inr_local(value: float) -> str:
    """Format ``value`` as rupees with Indian digit grouping.

    >>> _format_inr_local(123456.5)
    '₹1,23,456.50'
    >>> _format_inr_local(1000)
    '₹1,000'
    >>> _format_inr_local(-2500)
    '-₹2,500'
    """
    sign = "-" if value < 0 else ""
    amount = abs(float(value))
    whole = int(amount)
    paise = round((amount - whole) * 100)
    if paise == 100:  # e.g. 999.999 rounds up
        whole, paise = whole + 1, 0
    digits = str(whole)
    if len(digits) <= 3:
        grouped = digits
    else:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.append(head[-2:])
            head = head[:-2]
        if head:
            parts.append(head)
        grouped = ",".join(reversed(parts)) + "," + tail
    suffix = f".{paise:02d}" if paise else ""
    return f"{sign}₹{grouped}{suffix}"


try:  # pragma: no cover - depends on sibling modules present
    from .gst import format_inr  # type: ignore
except Exception:  # gst module absent or incompatible: stay independent
    format_inr = _format_inr_local


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


@dataclass
class SaleRecord:
    """One cleaned sales line."""

    customer: str
    product: str
    qty: float
    rate: float
    amount_paid: float
    date: Optional[date] = None
    raw_date: str = ""
    line_no: int = 0  # 1-based line/row in the source (header is line 1)
    duplicate: bool = False

    @property
    def line_total(self) -> float:
        return round(self.qty * self.rate, 2)

    @property
    def balance_due(self) -> float:
        return round(self.line_total - self.amount_paid, 2)

    @property
    def status(self) -> str:
        return "Pending" if self.balance_due > 0 else "Paid"

    def duplicate_key(self) -> tuple:
        return (
            self.date.isoformat() if self.date else self.raw_date.strip().lower(),
            self.customer.casefold(),
            self.product.casefold(),
            self.qty,
            self.rate,
        )


# ---------------------------------------------------------------------------
# Tolerant scalar parsing
# ---------------------------------------------------------------------------

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d-%m-%Y",
    "%d/%m/%Y",
    "%d.%m.%Y",
    "%Y/%m/%d",
    "%d-%b-%Y",
    "%d %b %Y",
    "%d-%m-%y",
    "%d/%m/%y",
)

_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")


def parse_date(value: object) -> Optional[date]:
    """Parse a date in any common Indian format; ``None`` if unparseable."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def parse_number(value: object) -> Optional[float]:
    """Parse ``₹1,250.50`` / ``Rs. 900`` / ``10 pcs`` style numbers.

    Returns ``None`` when no number is present at all (so callers can tell
    "missing" apart from a genuine zero). Parenthesised values are negative,
    as in accounting sheets.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return None
    negative = text.startswith("(") and text.endswith(")")
    cleaned = (
        text.replace(",", "")
        .replace("₹", " ")
        .replace("\u00a0", " ")
    )
    cleaned = re.sub(r"(?i)\brs\.?\b", " ", cleaned)
    match = _NUMBER_RE.search(cleaned)
    if not match:
        return None
    number = float(match.group())
    return -abs(number) if negative else number


# ---------------------------------------------------------------------------
# Sheet parsing
# ---------------------------------------------------------------------------

_HEADER_ALIASES = {
    "date": "date",
    "sale_date": "date",
    "bill_date": "date",
    "customer": "customer",
    "client": "customer",
    "party": "customer",
    "buyer": "customer",
    "product": "product",
    "item": "product",
    "goods": "product",
    "qty": "qty",
    "quantity": "qty",
    "rate": "rate",
    "price": "rate",
    "unit_price": "rate",
    "amount_paid": "amount_paid",
    "paid": "amount_paid",
    "amount_received": "amount_paid",
    "received": "amount_paid",
    "payment": "amount_paid",
}

_REQUIRED = ("date", "customer", "product", "qty", "rate", "amount_paid")


def _normalise_header(header: object) -> str:
    key = re.sub(r"[^a-z0-9]+", "_", str(header or "").strip().lower()).strip("_")
    return _HEADER_ALIASES.get(key, key)


def _clean_text(value: object) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _records_from_rows(
    rows: Sequence[dict],
    first_line_no: int = 2,
    line_nos: Optional[Sequence[int]] = None,
) -> tuple[list[SaleRecord], list[str]]:
    records: list[SaleRecord] = []
    errors: list[str] = []
    for offset, row in enumerate(rows):
        line_no = line_nos[offset] if line_nos is not None else first_line_no + offset
        normalised = {_normalise_header(k): v for k, v in row.items() if k is not None}
        if all(_clean_text(v) == "" for v in normalised.values()):
            continue  # blank spacer row: not an error
        customer = _clean_text(normalised.get("customer"))
        product = _clean_text(normalised.get("product"))
        qty = parse_number(normalised.get("qty"))
        rate = parse_number(normalised.get("rate"))
        paid = parse_number(normalised.get("amount_paid"))
        problems = []
        if not customer:
            problems.append("missing customer")
        if not product:
            problems.append("missing product")
        if qty is None:
            problems.append(f"unparseable qty {normalised.get('qty')!r}")
        if rate is None:
            problems.append(f"unparseable rate {normalised.get('rate')!r}")
        if problems:
            errors.append(f"Line {line_no}: " + "; ".join(problems) + " — row skipped")
            continue
        raw_date = _clean_text(normalised.get("date"))
        parsed_date = parse_date(normalised.get("date"))
        if parsed_date is None:
            errors.append(
                f"Line {line_no}: bad/missing date {raw_date!r} — row kept, date unset"
            )
        records.append(
            SaleRecord(
                customer=customer,
                product=product,
                qty=qty,  # type: ignore[arg-type]
                rate=rate,  # type: ignore[arg-type]
                amount_paid=paid if paid is not None else 0.0,
                date=parsed_date,
                raw_date=raw_date,
                line_no=line_no,
            )
        )
    _flag_duplicates(records)
    return records, errors


def _check_headers(headers: Iterable[object]) -> None:
    present = {_normalise_header(h) for h in headers}
    missing = [name for name in _REQUIRED if name not in present]
    if missing:
        raise ValueError(
            "Sales sheet is missing required column(s): "
            + ", ".join(missing)
            + f" (found: {', '.join(sorted(p for p in present if p)) or 'none'})"
        )


def parse_sales_csv(text: str) -> tuple[list[SaleRecord], list[str]]:
    """Parse sales CSV text into ``(records, errors)``.

    Expected columns (case-insensitive, common aliases accepted):
    ``date, customer, product, qty, rate, amount_paid``.
    """
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise ValueError("Sales CSV is empty — no header row found")
    _check_headers(reader.fieldnames)
    rows, line_nos = [], []
    for row in reader:  # DictReader skips blank lines; line_num stays truthful
        rows.append(row)
        line_nos.append(reader.line_num)
    return _records_from_rows(rows, line_nos=line_nos)


def _require_openpyxl():
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - env dependent
        raise RuntimeError(
            "Excel (.xlsx) support needs openpyxl: pip install openpyxl. "
            "CSV input/output works without it."
        ) from exc
    return openpyxl


def parse_sales_xlsx(path: Union[str, Path]) -> tuple[list[SaleRecord], list[str]]:
    """Parse the first sheet of an ``.xlsx`` sales file (needs openpyxl)."""
    openpyxl = _require_openpyxl()
    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.active
        rows = list(sheet.iter_rows(values_only=True))
    finally:
        workbook.close()
    if not rows:
        raise ValueError("Sales workbook is empty — no header row found")
    headers = ["" if h is None else str(h) for h in rows[0]]
    _check_headers(headers)
    dict_rows = [dict(zip(headers, row)) for row in rows[1:]]
    return _records_from_rows(dict_rows)


def read_sales(path: Union[str, Path]) -> tuple[list[SaleRecord], list[str]]:
    """Read a sales file by extension: ``.csv`` always, ``.xlsx`` via openpyxl."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return parse_sales_csv(path.read_text(encoding="utf-8-sig"))
    if suffix in {".xlsx", ".xlsm"}:
        return parse_sales_xlsx(path)
    raise ValueError(f"Unsupported sales file type {suffix!r} — use .csv or .xlsx")


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


def _flag_duplicates(records: Sequence[SaleRecord]) -> None:
    """Flag rows sharing date/customer/product/qty/rate. Never drops rows."""
    counts = Counter(r.duplicate_key() for r in records)
    for record in records:
        record.duplicate = counts[record.duplicate_key()] > 1


def summarise(records: Sequence[SaleRecord]) -> dict:
    """Aggregate sales records into a summary dict.

    Keys: ``total_orders``, ``total_sales``, ``collected``,
    ``pending_amount``, ``pending_orders``, ``duplicates_flagged``,
    ``top_product``, ``top_customer`` (``None`` when there are no records)
    and ``by_product`` (list of per-product dicts, best seller first).
    Product/customer grouping is case-insensitive; the first-seen spelling
    is used for display.
    """
    _flag_duplicates(records)
    pending = [r for r in records if r.balance_due > 0]

    def grouped(attr: str) -> list[dict]:
        buckets: dict[str, dict] = {}
        for record in records:
            name = getattr(record, attr)
            bucket = buckets.setdefault(
                name.casefold(),
                {attr: name, "orders": 0, "sales": 0.0, "collected": 0.0, "pending": 0.0},
            )
            bucket["orders"] += 1
            bucket["sales"] = round(bucket["sales"] + record.line_total, 2)
            bucket["collected"] = round(bucket["collected"] + record.amount_paid, 2)
            if record.balance_due > 0:
                bucket["pending"] = round(bucket["pending"] + record.balance_due, 2)
        return sorted(buckets.values(), key=lambda b: (-b["sales"], b[attr].casefold()))

    by_product = grouped("product")
    by_customer = grouped("customer")
    return {
        "total_orders": len(records),
        "total_sales": round(sum(r.line_total for r in records), 2),
        "collected": round(sum(r.amount_paid for r in records), 2),
        "pending_amount": round(sum(r.balance_due for r in pending), 2),
        "pending_orders": len(pending),
        "duplicates_flagged": sum(1 for r in records if r.duplicate),
        "top_product": by_product[0]["product"] if by_product else None,
        "top_customer": by_customer[0]["customer"] if by_customer else None,
        "by_product": by_product,
    }


def pending_payments(records: Sequence[SaleRecord]) -> list[SaleRecord]:
    """Records with money still due, largest balance first."""
    return sorted(
        (r for r in records if r.balance_due > 0),
        key=lambda r: (-r.balance_due, r.customer.casefold()),
    )


def alerts(records: Sequence[SaleRecord]) -> list[dict]:
    """Possible duplicates and bad/missing dates, for human verification."""
    _flag_duplicates(records)
    found: list[dict] = []
    for record in records:
        base = {
            "line_no": record.line_no,
            "date": record.date.isoformat() if record.date else record.raw_date,
            "customer": record.customer,
            "product": record.product,
        }
        if record.duplicate:
            found.append(
                {
                    **base,
                    "kind": "DUPLICATE",
                    "message": "Possible duplicate — verify, not dropped",
                }
            )
        if record.date is None:
            found.append(
                {
                    **base,
                    "kind": "BAD_DATE",
                    "message": f"Missing/invalid date {record.raw_date!r}",
                }
            )
    return found


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_summary_text(summary: dict) -> str:
    """Render :func:`summarise` output as a terminal-friendly report."""
    lines = [
        "FlowKaro Sales Report",
        "=" * 42,
        f"Total orders       : {summary['total_orders']}",
        f"Total sales        : {format_inr(summary['total_sales'])}",
        f"Collected          : {format_inr(summary['collected'])}",
        f"Pending            : {format_inr(summary['pending_amount'])}"
        f"  ({summary['pending_orders']} order(s))",
        f"Duplicates flagged : {summary['duplicates_flagged']} (kept, verify manually)",
        f"Top product        : {summary['top_product'] or '-'}",
        f"Top customer       : {summary['top_customer'] or '-'}",
    ]
    if summary.get("by_product"):
        lines += ["", "Sales by product:"]
        for row in summary["by_product"]:
            lines.append(
                f"  {row['product']:<28} {row['orders']:>3} order(s)"
                f"  {format_inr(row['sales']):>14}"
            )
    return "\n".join(lines)


_HEADER_FILL = "0E7C6B"  # FlowKaro teal


def _style_sheet(sheet, widths: Sequence[int]) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    fill = PatternFill("solid", fgColor=_HEADER_FILL)
    font = Font(color="FFFFFF", bold=True)
    for cell in sheet[1]:
        cell.fill, cell.font = fill, font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    sheet.freeze_panes = "A2"
    if sheet.max_row > 1:
        sheet.auto_filter.ref = sheet.dimensions
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width


def write_report_xlsx(records: Sequence[SaleRecord], path: Union[str, Path]) -> Path:
    """Write Summary/By_Product/Clean_Data/Pending_Payments/Alerts workbook.

    Needs openpyxl; raises ``RuntimeError`` with an install hint otherwise.
    Returns the path written.
    """
    openpyxl = _require_openpyxl()
    summary = summarise(records)
    workbook = openpyxl.Workbook()

    sheet = workbook.active
    sheet.title = "Summary"
    sheet.append(["Metric", "Value"])
    for label, value in [
        ("Total orders", summary["total_orders"]),
        ("Total sales (₹)", summary["total_sales"]),
        ("Collected (₹)", summary["collected"]),
        ("Pending (₹)", summary["pending_amount"]),
        ("Pending orders", summary["pending_orders"]),
        ("Duplicate rows flagged (not dropped)", summary["duplicates_flagged"]),
        ("Top product", summary["top_product"] or "-"),
        ("Top customer", summary["top_customer"] or "-"),
    ]:
        sheet.append([label, value])
    _style_sheet(sheet, [42, 22])

    sheet = workbook.create_sheet("By_Product")
    sheet.append(["Product", "Orders", "Sales (₹)", "Collected (₹)", "Pending (₹)"])
    for row in summary["by_product"]:
        sheet.append([row["product"], row["orders"], row["sales"], row["collected"], row["pending"]])
    _style_sheet(sheet, [32, 12, 16, 16, 16])

    sheet = workbook.create_sheet("Clean_Data")
    sheet.append(
        ["Date", "Customer", "Product", "Qty", "Rate (₹)", "Line Total (₹)",
         "Amount Paid (₹)", "Balance Due (₹)", "Status", "Duplicate?"]
    )
    for r in sorted(records, key=lambda r: (r.date is None, r.date or date.min, r.customer.casefold())):
        sheet.append(
            [r.date, r.customer, r.product, r.qty, r.rate, r.line_total,
             r.amount_paid, r.balance_due, r.status, "Yes" if r.duplicate else ""]
        )
    _style_sheet(sheet, [14, 30, 30, 10, 14, 16, 16, 16, 12, 12])

    sheet = workbook.create_sheet("Pending_Payments")
    sheet.append(["Date", "Customer", "Product", "Qty", "Line Total (₹)", "Amount Paid (₹)", "Balance Due (₹)"])
    for r in pending_payments(records):
        sheet.append([r.date, r.customer, r.product, r.qty, r.line_total, r.amount_paid, r.balance_due])
    _style_sheet(sheet, [14, 30, 30, 10, 16, 16, 16])

    sheet = workbook.create_sheet("Alerts")
    sheet.append(["Line", "Kind", "Date", "Customer", "Product", "Message"])
    for alert in alerts(records):
        sheet.append([alert["line_no"], alert["kind"], alert["date"],
                      alert["customer"], alert["product"], alert["message"]])
    _style_sheet(sheet, [10, 14, 14, 30, 30, 44])

    for ws in workbook.worksheets:
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, date):
                    cell.number_format = "DD-MMM-YYYY"
    path = Path(path)
    workbook.save(path)
    return path
