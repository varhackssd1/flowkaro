"""Polite payment reminders for Indian small businesses.

Track who owes what, group dues by how overdue they are, and draft a
respectful Hinglish reminder for each one. The tone escalates with age
-- gentle heads-up, friendly nudge, then an honest "koi dikkat ho to
bataiye, milkar plan bana lete hain" -- but it is never threatening.
Customers who are treated with respect come back; a reminder should
protect the relationship, not burn it.

Example (synthetic data)::

    >>> from datetime import date
    >>> due = DuePayment("Rahul Sharma", "9876543210", 1500,
    ...                  date(2026, 1, 5), invoice_no="INV-101")
    >>> bucket(due, date(2026, 1, 10))
    'overdue_1_7'
    >>> msg = reminder_message(due, "Sharma Salon",
    ...                        upi_id="sharmasalon@okhdfcbank",
    ...                        today=date(2026, 1, 10))
    >>> msg.splitlines()[0], "₹1,500" in msg
    ('Namaste Rahul Sharma ji,', True)

Standard library only.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Iterable, NamedTuple, Union

__all__ = [
    "DuePayment",
    "ReminderPlan",
    "BUCKETS",
    "bucket",
    "format_inr",
    "reminder_message",
    "plan_reminders",
    "parse_dues_csv",
]

#: Bucket names, from least to most urgent.
BUCKETS = (
    "upcoming",
    "due_today",
    "overdue_1_7",
    "overdue_8_30",
    "overdue_30_plus",
)

# Sort rank: higher means more urgent (BUCKETS is least-to-most urgent).
_URGENCY = {name: i for i, name in enumerate(BUCKETS)}

DateLike = Union[date, datetime, str]


def _coerce_date(value: DateLike, field: str = "date") -> date:
    """Accept a date, datetime, or DD-MM-YYYY / YYYY-MM-DD / DD/MM/YYYY string."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    raise ValueError(
        f"Invalid {field} {value!r}: expected a date or a "
        "DD-MM-YYYY / YYYY-MM-DD string."
    )


def _coerce_amount(value: object) -> Decimal:
    """Accept int/float/str/Decimal amounts, tolerating ₹, commas, 'Rs.'."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        raise ValueError(f"Invalid amount {value!r}.")
    if isinstance(value, (int, float)):
        return Decimal(str(value))
    if isinstance(value, str):
        text = value.strip()
        text = re.sub(r"(?i)^(₹|rs\.?|inr)\s*", "", text)
        text = text.replace(",", "").replace("₹", "").strip()
        if text.endswith("/-"):
            text = text[:-2].strip()
        try:
            return Decimal(text)
        except InvalidOperation:
            raise ValueError(f"Invalid amount {value!r}.") from None
    raise ValueError(f"Invalid amount {value!r}.")


@dataclass
class DuePayment:
    """One amount a customer owes the business.

    ``amount`` is stored as :class:`~decimal.Decimal` (pass an int,
    float or string like ``"₹1,500"``). ``due_date`` accepts a
    :class:`~datetime.date` or a ``DD-MM-YYYY`` / ``YYYY-MM-DD``
    string. ``amount <= 0`` means settled/paid; such rows are skipped
    by :func:`plan_reminders`.
    """

    customer: str
    phone: str
    amount: Decimal
    due_date: date
    invoice_no: str | None = None

    def __post_init__(self) -> None:
        self.customer = str(self.customer).strip()
        self.phone = str(self.phone).strip()
        self.amount = _coerce_amount(self.amount)
        self.due_date = _coerce_date(self.due_date, "due_date")
        if self.invoice_no is not None:
            self.invoice_no = str(self.invoice_no).strip() or None

    @property
    def is_paid(self) -> bool:
        """True when nothing is owed (``amount <= 0``)."""
        return self.amount <= 0


def format_inr(amount: Decimal | int | float | str) -> str:
    """Format an amount in Indian style: ``₹1,00,000``, ``₹1,500.50``.

    Paise are shown only when non-zero. Negatives render as ``-₹500``.
    """
    value = _coerce_amount(amount)
    sign = "-" if value < 0 else ""
    value = abs(value)
    rupees = int(value)
    paise = int((value - rupees) * 100)
    digits = str(rupees)
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        grouped = ",".join(parts + [tail])
    else:
        grouped = digits
    text = f"{sign}₹{grouped}"
    if paise:
        text += f".{paise:02d}"
    return text


def bucket(due: DuePayment | DateLike, today: DateLike | None = None) -> str:
    """Classify a due payment by age relative to ``today``.

    ``due`` may be a :class:`DuePayment` or a plain due date.
    ``today`` defaults to the real today. Returns one of
    :data:`BUCKETS`: ``"upcoming"``, ``"due_today"``,
    ``"overdue_1_7"`` (1-7 days late), ``"overdue_8_30"`` (8-30 days
    late) or ``"overdue_30_plus"`` (more than 30 days late).
    """
    due_date = due.due_date if isinstance(due, DuePayment) else _coerce_date(due, "due_date")
    today_date = date.today() if today is None else _coerce_date(today, "today")
    days_late = (today_date - due_date).days
    if days_late < 0:
        return "upcoming"
    if days_late == 0:
        return "due_today"
    if days_late <= 7:
        return "overdue_1_7"
    if days_late <= 30:
        return "overdue_8_30"
    return "overdue_30_plus"


def _pretty_date(value: date) -> str:
    return value.strftime("%d %b %Y").lstrip("0")


def reminder_message(
    due: DuePayment,
    business_name: str | None = None,
    upi_id: str | None = None,
    today: DateLike | None = None,
) -> str:
    """Draft a polite Hinglish reminder for one due payment.

    The wording escalates gently with the bucket (see :func:`bucket`)
    but never threatens: older dues invite the customer to talk and
    make a plan together. Includes the amount in Indian format, the
    due date, the invoice number when present, and the UPI id when
    given. Raises :class:`ValueError` if nothing is owed.
    """
    if due.is_paid:
        raise ValueError(
            f"No reminder needed: {due.customer or 'customer'} owes "
            f"{format_inr(due.amount)} (already settled)."
        )
    today_date = date.today() if today is None else _coerce_date(today, "today")
    age = bucket(due, today_date)
    amount = format_inr(due.amount)
    due_on = _pretty_date(due.due_date)
    invoice = f" (Invoice {due.invoice_no})" if due.invoice_no else ""
    name = due.customer or "Customer"

    if age == "upcoming":
        body = (
            f"Ek chhota sa heads-up: {amount}{invoice} ki payment "
            f"{due_on} ko due hai. Aaram se, date tak kar dijiyega. "
            "Koi sawaal ho to bataiye."
        )
    elif age == "due_today":
        body = (
            f"Gentle reminder: {amount}{invoice} ki payment aaj "
            f"({due_on}) due hai. Jab convenient ho, bhej dijiyega."
        )
    elif age == "overdue_1_7":
        body = (
            f"Shayad busy honge, isliye yaad dila raha/rahi hoon: "
            f"{amount}{invoice} ki payment {due_on} ko due thi. "
            "Jab convenient ho, bhej dijiyega. Dhanyavaad!"
        )
    elif age == "overdue_8_30":
        body = (
            f"{amount}{invoice} ki payment {due_on} ko due thi, kuch din "
            "ho gaye hain. Agar koi dikkat hai to bejhijhak bataiye — "
            "hum milkar aaram se plan bana lenge. Agar sab theek hai to "
            "jab possible ho, bhej dijiyega."
        )
    else:  # overdue_30_plus
        body = (
            f"{amount}{invoice} ki payment {due_on} ko due thi, kaafi "
            "samay ho gaya hai. Hum samajhte hain kabhi-kabhi pareshani "
            "aa jaati hai — please bataiye kab tak possible hoga, ya "
            "baat karke koi aasan solution nikaal lete hain. "
            "Aapka saath hamare liye important hai."
        )

    lines = [f"Namaste {name} ji,", body]
    upi = str(upi_id).strip() if upi_id else ""
    if upi:
        lines.append(
            f"UPI par bhej sakte hain: {upi}. "
            "Screenshot bhej dijiyega, receipt mil jayegi."
        )
    business = str(business_name).strip() if business_name else ""
    if business:
        lines.append(f"— {business}")
    return "\n".join(lines)


class ReminderPlan(NamedTuple):
    """One planned reminder: the due, its bucket, and the message."""

    due: DuePayment
    bucket: str
    message: str


def plan_reminders(
    dues: Iterable[DuePayment],
    today: DateLike | None = None,
    *,
    business_name: str | None = None,
    upi_id: str | None = None,
) -> list[ReminderPlan]:
    """Plan reminders for all unpaid dues, most urgent first.

    Settled rows (``amount <= 0``) are skipped. Ordering: oldest
    bucket first (``overdue_30_plus`` down to ``upcoming``), then
    earliest due date, then largest amount. Each item unpacks as
    ``(due, bucket, message)``.
    """
    today_date = date.today() if today is None else _coerce_date(today, "today")
    plan = [
        ReminderPlan(
            due=due,
            bucket=bucket(due, today_date),
            message=reminder_message(
                due, business_name, upi_id=upi_id, today=today_date
            ),
        )
        for due in dues
        if not due.is_paid
    ]
    plan.sort(
        key=lambda item: (
            -_URGENCY[item.bucket],
            item.due.due_date,
            -item.due.amount,
            item.due.customer.lower(),
        )
    )
    return plan


_HEADER_ALIASES = {
    "customer": "customer",
    "name": "customer",
    "customer_name": "customer",
    "phone": "phone",
    "mobile": "phone",
    "phone_number": "phone",
    "mobile_number": "phone",
    "amount": "amount",
    "due_amount": "amount",
    "due_date": "due_date",
    "date": "due_date",
    "invoice_no": "invoice_no",
    "invoice": "invoice_no",
    "invoice_number": "invoice_no",
}

_REQUIRED_HEADERS = ("customer", "phone", "amount", "due_date")


def parse_dues_csv(text: str) -> tuple[list[DuePayment], list[str]]:
    """Parse dues from CSV text, collecting row errors instead of crashing.

    Expected headers: ``customer,phone,amount,due_date`` with optional
    ``invoice_no`` (any order, case-insensitive; a few aliases like
    ``name``/``mobile``/``invoice`` also work). Amounts may carry ``₹``,
    ``Rs.`` and commas (``₹1,500``); dates may be ``DD-MM-YYYY`` or
    ``YYYY-MM-DD`` (``DD/MM/YYYY`` too).

    Returns ``(dues, errors)`` where ``errors`` holds one human-readable
    string per bad row, e.g. ``"Row 3: invalid amount 'abc'."``. Blank
    lines are skipped. A missing header or empty input yields no dues
    and a single explanatory error.
    """
    if text is None or not str(text).strip():
        return [], ["CSV is empty: expected a header row "
                    "customer,phone,amount,due_date[,invoice_no]."]
    reader = csv.reader(io.StringIO(str(text).lstrip("\ufeff")))
    rows = [row for row in reader]
    if not rows:
        return [], ["CSV is empty: expected a header row "
                    "customer,phone,amount,due_date[,invoice_no]."]

    header = [cell.strip().lower().replace(" ", "_") for cell in rows[0]]
    columns: dict[str, int] = {}
    for index, name in enumerate(header):
        canonical = _HEADER_ALIASES.get(name)
        if canonical and canonical not in columns:
            columns[canonical] = index
    missing = [name for name in _REQUIRED_HEADERS if name not in columns]
    if missing:
        return [], [
            "Missing required header(s): " + ", ".join(missing)
            + ". Expected customer,phone,amount,due_date[,invoice_no]."
        ]

    def cell(row: list[str], field: str) -> str:
        index = columns.get(field)
        if index is None or index >= len(row):
            return ""
        return row[index].strip()

    dues: list[DuePayment] = []
    errors: list[str] = []
    for offset, row in enumerate(rows[1:]):
        row_no = offset + 2  # header is row 1
        if not row or all(not c.strip() for c in row):
            continue
        customer = cell(row, "customer")
        phone = cell(row, "phone")
        amount_text = cell(row, "amount")
        date_text = cell(row, "due_date")
        invoice_no = cell(row, "invoice_no") or None
        problems = []
        if not customer:
            problems.append("customer is empty")
        if not phone:
            problems.append("phone is empty")
        amount = None
        if not amount_text:
            problems.append("amount is empty")
        else:
            try:
                amount = _coerce_amount(amount_text)
            except ValueError:
                problems.append(f"invalid amount {amount_text!r}")
        due_date = None
        if not date_text:
            problems.append("due_date is empty")
        else:
            try:
                due_date = _coerce_date(date_text, "due_date")
            except ValueError:
                problems.append(
                    f"invalid due_date {date_text!r} "
                    "(expected DD-MM-YYYY or YYYY-MM-DD)"
                )
        if problems:
            errors.append(f"Row {row_no}: " + "; ".join(problems) + ".")
            continue
        dues.append(
            DuePayment(
                customer=customer,
                phone=phone,
                amount=amount,
                due_date=due_date,
                invoice_no=invoice_no,
            )
        )
    return dues, errors
