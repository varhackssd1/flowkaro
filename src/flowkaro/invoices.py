"""Invoice-text extraction and register building for Indian small businesses.

Accepts *already-extracted* invoice text (from a ``.txt`` export, a digital
PDF's text layer, or an OCR step upstream — PDF/OCR extraction itself is
out of scope here) and pulls out vendor, invoice number, date, GSTIN,
subtotal, GST and total with tolerant regexes: ``Rs``/``₹``, comma-grouped
numbers, label variants (``Invoice No`` / ``Invoice #`` / ``Bill No``) and
``GST`` / ``CGST``+``SGST`` / ``IGST`` tax lines.

Every invoice is validated and flagged rather than silently trusted:
``TOTAL_MISMATCH``, ``MISSING_GSTIN``, ``INVALID_GSTIN_FORMAT``,
``MISSING_FIELDS`` and (across a batch) ``DUPLICATE``.

This is bookkeeping automation, **not** GST filing or tax advice. GSTIN
checking is a basic format pattern only — it does not verify registration
or checksum. All example data shipped with FlowKaro is synthetic, with
clearly fictional GSTINs.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Optional, Sequence, Union

__all__ = [
    "InvoiceRecord",
    "extract_invoice",
    "process_invoices",
    "register_csv",
    "write_register_xlsx",
    "TOTAL_MISMATCH",
    "MISSING_GSTIN",
    "INVALID_GSTIN_FORMAT",
    "MISSING_FIELDS",
    "DUPLICATE",
]

TOTAL_MISMATCH = "TOTAL_MISMATCH"
MISSING_GSTIN = "MISSING_GSTIN"
INVALID_GSTIN_FORMAT = "INVALID_GSTIN_FORMAT"
MISSING_FIELDS = "MISSING_FIELDS"
DUPLICATE = "DUPLICATE"

#: Basic GSTIN shape: 2-digit state code, 10-char PAN, entity code, 'Z',
#: check character. Format only — no checksum or registration lookup.
GSTIN_RE = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")

#: Totals may differ by rounding; flag only beyond one rupee.
MISMATCH_TOLERANCE = 1.0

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

_MONEY = r"(-?[\d,]+(?:\.\d{1,2})?)"
_CURRENCY = r"(?:₹|rs\.?|inr)?\s*"


@dataclass
class InvoiceRecord:
    """One extracted invoice, with validation flags."""

    source: str = ""
    vendor: str = ""
    invoice_no: str = ""
    date: Optional[date] = None
    gstin: str = ""
    subtotal: Optional[float] = None
    gst_amount: Optional[float] = None
    gst_rate: Optional[float] = None  # percent, e.g. 18.0
    total: Optional[float] = None
    cgst_amount: Optional[float] = None
    sgst_amount: Optional[float] = None
    igst_amount: Optional[float] = None
    missing_fields: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)

    @property
    def expected_total(self) -> Optional[float]:
        """Subtotal + tax, or ``None`` when either side is unknown."""
        if self.subtotal is None:
            return None
        return round(self.subtotal + (self.gst_amount or 0.0), 2)

    @property
    def is_clean(self) -> bool:
        return not self.flags


# ---------------------------------------------------------------------------
# Field extraction
# ---------------------------------------------------------------------------


def _money(text: Optional[str]) -> Optional[float]:
    if text is None:
        return None
    cleaned = text.replace(",", "").strip()
    try:
        return round(float(cleaned), 2)
    except ValueError:
        return None


def _parse_date(text: str) -> Optional[date]:
    text = re.sub(r"\s+", " ", text).strip(" :")
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _search(pattern: str, text: str) -> Optional[str]:
    match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
    return match.group(1).strip() if match else None


def _extract_vendor(text: str) -> str:
    labelled = _search(
        r"^\s*(?:vendor|seller|supplier|from|billed\s+by)\s*[:\-]\s*(.+)$", text
    )
    if labelled:
        return re.sub(r"\s+", " ", labelled).strip(" ,")
    # Fallback: first meaningful line that is not a document heading.
    for line in text.splitlines():
        candidate = line.strip()
        if not candidate:
            continue
        if re.search(
            r"(?i)tax\s+invoice|bill\s+of\s+supply|demo\s+data|\(\s*demo", candidate
        ) or re.fullmatch(r"(?i)invoice|bill", candidate):
            continue
        if ":" in candidate:  # a labelled field, not a name
            continue
        return re.sub(r"\s+", " ", candidate).strip(" ,")
    return ""


def _extract_tax(lines: Sequence[str], record: InvoiceRecord) -> None:
    """Fill gst_amount/gst_rate from GST, CGST+SGST or IGST lines."""
    components: dict[str, tuple[Optional[float], Optional[float]]] = {}
    for line in lines:
        match = re.match(
            r"\s*(cgst|sgst|igst|gst|tax)\b\s*(?:@|\(|\s)*\s*([\d.]+)?\s*%?\s*\)?"
            r"\s*[:\-]?\s*" + _CURRENCY + _MONEY,
            line,
            re.IGNORECASE,
        )
        if not match:
            continue
        kind = match.group(1).lower()
        rate = float(match.group(2)) if match.group(2) else None
        components[kind] = (rate, _money(match.group(3)))

    if "cgst" in components or "sgst" in components:
        record.cgst_amount = components.get("cgst", (None, None))[1]
        record.sgst_amount = components.get("sgst", (None, None))[1]
        amounts = [a for a in (record.cgst_amount, record.sgst_amount) if a is not None]
        rates = [
            components[k][0]
            for k in ("cgst", "sgst")
            if k in components and components[k][0] is not None
        ]
        record.gst_amount = round(sum(amounts), 2) if amounts else None
        record.gst_rate = round(sum(rates), 2) if rates else None
    elif "igst" in components:
        record.igst_amount = components["igst"][1]
        record.gst_amount = record.igst_amount
        record.gst_rate = components["igst"][0]
    elif "gst" in components or "tax" in components:
        rate, amount = components.get("gst") or components["tax"]
        record.gst_amount, record.gst_rate = amount, rate

    if record.gst_rate is None and record.gst_amount and record.subtotal:
        record.gst_rate = round(record.gst_amount / record.subtotal * 100, 2)


def extract_invoice(text: str, source: str = "") -> InvoiceRecord:
    """Extract and validate one invoice from its text.

    ``source`` is a label for the origin (usually a filename) carried into
    the register. Duplicate detection needs a batch — see
    :func:`process_invoices`.
    """
    record = InvoiceRecord(source=source)
    record.vendor = _extract_vendor(text)
    record.invoice_no = (
        _search(
            r"(?:invoice|bill|inv)\s*(?:no\.?|number|#)\s*[:\-]?\s*([A-Za-z0-9][\w\-/]*)",
            text,
        )
        or ""
    )
    date_text = _search(
        r"(?:invoice\s+date|bill\s+date|date)\s*[:\-]\s*"
        r"([0-9]{1,4}[-/. ][A-Za-z0-9]{2,9}[-/. ][0-9]{2,4})",
        text,
    )
    record.date = _parse_date(date_text) if date_text else None

    gstin = _search(r"(?:gstin|gst\s*(?:no\.?|number|reg\.?))\s*[:\-]?\s*([A-Za-z0-9\-]{3,20})", text)
    if gstin is None:  # bare GSTIN somewhere in the text
        bare = re.search(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b", text)
        gstin = bare.group(0) if bare else None
    record.gstin = re.sub(r"[\s\-]", "", gstin).upper() if gstin else ""

    record.subtotal = _money(
        _search(
            r"^\s*(?:sub\s*total|taxable\s+(?:value|amount)|amount\s+before\s+tax)"
            r"\s*[:\-]?\s*" + _CURRENCY + _MONEY,
            text,
        )
    )
    record.total = _money(
        _search(
            r"^\s*(?:grand\s+total|invoice\s+total|total\s+amount|amount\s+payable|total)"
            r"\s*[:\-]?\s*" + _CURRENCY + _MONEY,
            text,
        )
    )
    _extract_tax(text.splitlines(), record)
    _validate(record)
    return record


def _validate(record: InvoiceRecord) -> None:
    flags: list[str] = []
    record.missing_fields = [
        name
        for name, value in (
            ("vendor", record.vendor),
            ("invoice_no", record.invoice_no),
            ("date", record.date),
            ("subtotal", record.subtotal),
            ("total", record.total),
        )
        if value in ("", None)
    ]
    if record.missing_fields:
        flags.append(MISSING_FIELDS)
    if not record.gstin:
        flags.append(MISSING_GSTIN)
    elif not GSTIN_RE.match(record.gstin):
        flags.append(INVALID_GSTIN_FORMAT)
    expected = record.expected_total
    if (
        expected is not None
        and record.total is not None
        and abs(expected - record.total) > MISMATCH_TOLERANCE
    ):
        flags.append(TOTAL_MISMATCH)
    # Preserve DUPLICATE if re-validating after batch processing.
    if DUPLICATE in record.flags:
        flags.append(DUPLICATE)
    record.flags = flags


# ---------------------------------------------------------------------------
# Batch processing
# ---------------------------------------------------------------------------


def process_invoices(
    texts: dict[str, str],
) -> tuple[list[InvoiceRecord], dict]:
    """Extract a batch ``{source_label: invoice_text}`` and flag duplicates.

    Two invoices are duplicates when vendor (case-insensitive) and invoice
    number both match. Returns ``(records, summary)`` in input order.
    """
    records = [extract_invoice(text, source=source) for source, text in texts.items()]
    keys = [
        (r.vendor.casefold(), r.invoice_no.casefold())
        for r in records
        if r.vendor and r.invoice_no
    ]
    counts = Counter(keys)
    for record in records:
        key = (record.vendor.casefold(), record.invoice_no.casefold())
        if record.vendor and record.invoice_no and counts[key] > 1:
            if DUPLICATE not in record.flags:
                record.flags.append(DUPLICATE)
    summary = {
        "total_invoices": len(records),
        "total_value": round(sum(r.total or 0.0 for r in records), 2),
        "subtotal_total": round(sum(r.subtotal or 0.0 for r in records), 2),
        "gst_total": round(sum(r.gst_amount or 0.0 for r in records), 2),
        "mismatches": sum(1 for r in records if TOTAL_MISMATCH in r.flags),
        "duplicates_flagged": sum(1 for r in records if DUPLICATE in r.flags),
        "missing_gstin": sum(1 for r in records if MISSING_GSTIN in r.flags),
        "flagged": sum(1 for r in records if r.flags),
        "clean": sum(1 for r in records if not r.flags),
    }
    return records, summary


# ---------------------------------------------------------------------------
# Register output
# ---------------------------------------------------------------------------

_REGISTER_COLUMNS = [
    "source", "vendor", "invoice_no", "date", "gstin", "subtotal",
    "gst_rate", "gst_amount", "total", "expected_total", "flags",
]


def _register_row(record: InvoiceRecord) -> list:
    return [
        record.source,
        record.vendor,
        record.invoice_no,
        record.date.isoformat() if record.date else "",
        record.gstin,
        "" if record.subtotal is None else f"{record.subtotal:.2f}",
        "" if record.gst_rate is None else f"{record.gst_rate:g}",
        "" if record.gst_amount is None else f"{record.gst_amount:.2f}",
        "" if record.total is None else f"{record.total:.2f}",
        "" if record.expected_total is None else f"{record.expected_total:.2f}",
        ";".join(record.flags) if record.flags else "OK",
    ]


def register_csv(records: Sequence[InvoiceRecord]) -> str:
    """Render the invoice register as a CSV string."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(_REGISTER_COLUMNS)
    for record in records:
        writer.writerow(_register_row(record))
    return buffer.getvalue()


def _require_openpyxl():
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - env dependent
        raise RuntimeError(
            "Excel (.xlsx) output needs openpyxl: pip install openpyxl. "
            "register_csv() works without it."
        ) from exc
    return openpyxl


def write_register_xlsx(
    records: Sequence[InvoiceRecord], path: Union[str, Path]
) -> Path:
    """Write Summary + Invoice_Register workbook; flagged rows highlighted.

    Needs openpyxl; raises ``RuntimeError`` with an install hint otherwise.
    Returns the path written.
    """
    openpyxl = _require_openpyxl()
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    summary = {
        "total_invoices": len(records),
        "total_value": round(sum(r.total or 0.0 for r in records), 2),
        "mismatches": sum(1 for r in records if TOTAL_MISMATCH in r.flags),
        "duplicates_flagged": sum(1 for r in records if DUPLICATE in r.flags),
        "flagged": sum(1 for r in records if r.flags),
    }
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Summary"
    sheet.append(["Metric", "Value"])
    for label, value in [
        ("Invoices processed", summary["total_invoices"]),
        ("Total value (₹)", summary["total_value"]),
        ("Total mismatches flagged", summary["mismatches"]),
        ("Duplicates flagged", summary["duplicates_flagged"]),
        ("Invoices needing review", summary["flagged"]),
    ]:
        sheet.append([label, value])

    register = workbook.create_sheet("Invoice_Register")
    register.append([c.replace("_", " ").title() for c in _REGISTER_COLUMNS])
    for record in records:
        row = _register_row(record)
        # Keep money numeric in Excel rather than text.
        for index in (5, 6, 7, 8, 9):
            row[index] = float(row[index]) if row[index] != "" else None
        row[3] = record.date
        register.append(row)

    header_fill = PatternFill("solid", fgColor="0E7C6B")  # FlowKaro teal
    header_font = Font(color="FFFFFF", bold=True)
    yellow = PatternFill("solid", fgColor="FFF2CC")
    for ws, widths in (
        (sheet, [34, 20]),
        (register, [24, 28, 16, 14, 20, 15, 11, 15, 15, 16, 30]),
    ):
        for cell in ws[1]:
            cell.fill, cell.font = header_fill, header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.freeze_panes = "A2"
        if ws.max_row > 1:
            ws.auto_filter.ref = ws.dimensions
        for index, width in enumerate(widths, start=1):
            ws.column_dimensions[get_column_letter(index)].width = width
    for row_index, record in enumerate(records, start=2):
        register.cell(row_index, 4).number_format = "DD-MMM-YYYY"
        if record.flags:
            for cell in register[row_index]:
                cell.fill = yellow
    path = Path(path)
    workbook.save(path)
    return path
