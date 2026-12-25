"""Lead capture and follow-up tracking for Indian small businesses.

Turn a raw WhatsApp enquiry (``"Mera naam Rahul hai, haircut book
karna hai, 98765 43210"``) into a structured :class:`Lead`, keep leads
in a simple in-memory tracker, and export/import them as CSV so the
list can live in a spreadsheet -- no database, no lock-in.

Example (synthetic data)::

    >>> lead = parse_lead_message(
    ...     "Hi, mera naam Rahul Sharma hai. Mujhe haircut book karna "
    ...     "hai. Mera number 98765 43210 hai.")
    >>> lead.name, lead.phone, lead.status
    ('Rahul Sharma', '9876543210', 'new')
    >>> tracker = LeadTracker([lead])
    >>> tracker.set_status("9876543210", "booked").status
    'booked'

Standard library only.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, Iterator, Union

__all__ = [
    "Lead",
    "LeadTracker",
    "ALLOWED_STATUSES",
    "parse_lead_message",
]

#: Allowed lead pipeline statuses, in funnel order.
ALLOWED_STATUSES = ("new", "contacted", "booked", "paid", "done", "lost")

# Statuses that no longer need follow-up.
_CLOSED_STATUSES = frozenset({"done", "lost"})

DateLike = Union[date, datetime, str]


def _coerce_date(value: DateLike, field_name: str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                return datetime.strptime(text, fmt).date()
            except ValueError:
                continue
    raise ValueError(
        f"Invalid {field_name} {value!r}: expected a date or a "
        "YYYY-MM-DD / DD-MM-YYYY string."
    )


def _phone_key(phone: object) -> str:
    """Comparison key for a phone: bare 10-digit subscriber number."""
    digits = re.sub(r"\D", "", str(phone or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


@dataclass
class Lead:
    """One enquiry from a potential customer.

    ``status`` must be one of :data:`ALLOWED_STATUSES`. ``created``
    defaults to today; ``follow_up`` is the date to chase this lead
    next (``None`` = no follow-up scheduled). Dates accept
    :class:`~datetime.date` objects or ``YYYY-MM-DD`` /
    ``DD-MM-YYYY`` strings.
    """

    name: str = ""
    phone: str = ""
    need: str = ""
    source: str = "whatsapp"
    status: str = "new"
    created: date = field(default_factory=date.today)
    follow_up: date | None = None

    def __post_init__(self) -> None:
        self.name = str(self.name or "").strip()
        self.phone = str(self.phone or "").strip()
        self.need = str(self.need or "").strip()
        self.source = str(self.source or "whatsapp").strip() or "whatsapp"
        status = str(self.status or "new").strip().lower()
        if status not in ALLOWED_STATUSES:
            raise ValueError(
                f"Invalid status {self.status!r}. "
                f"Allowed statuses: {', '.join(ALLOWED_STATUSES)}."
            )
        self.status = status
        self.created = _coerce_date(self.created, "created")
        if self.follow_up is None or (
            isinstance(self.follow_up, str) and not self.follow_up.strip()
        ):
            self.follow_up = None
        else:
            self.follow_up = _coerce_date(self.follow_up, "follow_up")


# Indian mobile: optional +91 / 91 / 0 prefix, then 10 digits starting
# 6-9, written continuously or as 5+5 with a space or dash. The
# lookarounds stop us matching inside longer digit strings (order ids).
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+91[\s\-]?|91[\s\-]?|0)?"
    r"([6-9]\d{4})[\s\-]?(\d{5})(?!\d)"
)

# "my name is X" / "mera naam X hai" / "main X hoon" / "naam: X" ...
# The name capture stops at punctuation or a stopword (see below).
_NAME_PATTERNS = (
    re.compile(
        r"(?i)\b(?:my name is|mera naam|mera name|name is|naam hai|"
        r"naam|name)\s*[:\-]?\s+"
        r"([A-Za-z][A-Za-z.'-]*(?:\s+[A-Za-z][A-Za-z.'-]*){0,2})"
    ),
    re.compile(
        r"(?i)\b(?:i am|i'm|this is|main|mein)\s+"
        r"([A-Z][A-Za-z.'-]*(?:\s+[A-Z][A-Za-z.'-]*){0,2})"
    ),
)

# Words that end a name rather than being part of it.
_NAME_STOPWORDS = frozenset({
    "hai", "hoon", "hun", "hu", "and", "aur", "mujhe", "muje", "i",
    "want", "chahiye", "need", "from", "se", "ka", "ki", "ko",
    "please", "plz", "book", "booking", "for", "ke", "liye",
})

# Filler phrases left behind once the phone number is removed.
_FILLER_RE = re.compile(
    r"(?i)\b(?:mera|my|contact|phone|mobile|whatsapp)?\s*"
    r"(?:number|mobile|phone|contact)\s*(?:hai|is|:)?\b"
    r"|\bcall\s+(?:me\s+)?(?:on|karna|kijiye)?\b"
)
_GREETING_RE = re.compile(
    r"(?i)^\s*(?:hi+|hello+|hey|namaste|namaskar|good\s+"
    r"(?:morning|afternoon|evening))\b[\s,!.]*"
)


def _clean_name(raw: str) -> str:
    words = []
    for word in raw.split():
        if word.lower().strip(".'-") in _NAME_STOPWORDS:
            break
        words.append(word.strip(".,"))
    return " ".join(words).strip().title()


def _clean_need(text: str) -> str:
    text = _FILLER_RE.sub(" ", text)
    text = _GREETING_RE.sub("", text)
    # Drop dangling connectors/punctuation left by removed fragments.
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"(?i)^[\s,.\-:;]*(?:hai|hoon|hun|and|aur)\b[\s,.\-:;]*", "", text)
    # Only dangling conjunctions at the end; a trailing "hai" usually
    # belongs to the need itself ("...book karna hai").
    text = re.sub(r"(?i)[\s,.\-:;]*(?:and|aur)[\s,.\-:;]*$", "", text)
    text = re.sub(r"\s+([,.!?])", r"\1", text)
    text = re.sub(r"([,.!?])\s*([,.!?])+", r"\1", text)
    return text.strip(" ,.-:;")


def parse_lead_message(
    text: str,
    source: str = "whatsapp",
    today: DateLike | None = None,
) -> Lead:
    """Best-effort parse of a raw enquiry message into a :class:`Lead`.

    Extracts an Indian mobile number (stored as the bare 10-digit
    number), a name from hints like ``"my name is X"`` /
    ``"mera naam X hai"`` / ``"main X hoon"``, and treats whatever
    text remains as the customer's ``need``. The lead starts as
    ``status="new"`` with a follow-up scheduled for the next day, so a
    fresh enquiry is never forgotten. Anything not found is left
    empty -- this never raises on odd message text.

    Synthetic example::

        >>> lead = parse_lead_message(
        ...     "My name is Priya Verma, I want a facial appointment "
        ...     "this Sunday. Call me on +91 98111 22233")
        >>> lead.name, lead.phone
        ('Priya Verma', '9811122233')
        >>> "facial" in lead.need
        True
    """
    if not isinstance(text, str):
        raise TypeError(f"text must be a string, got {type(text).__name__}.")
    created = date.today() if today is None else _coerce_date(today, "today")
    remaining = text

    phone = ""
    phone_match = _PHONE_RE.search(remaining)
    if phone_match:
        phone = phone_match.group(1) + phone_match.group(2)
        remaining = remaining[: phone_match.start()] + " " + remaining[phone_match.end():]

    name = ""
    for pattern in _NAME_PATTERNS:
        name_match = pattern.search(remaining)
        if name_match:
            candidate = _clean_name(name_match.group(1))
            if candidate:
                name = candidate
                # Remove only the introduction phrase, keep the rest.
                remaining = (
                    remaining[: name_match.start()]
                    + " "
                    + remaining[name_match.end():]
                )
                break

    return Lead(
        name=name,
        phone=phone,
        need=_clean_need(remaining),
        source=source,
        status="new",
        created=created,
        follow_up=created + timedelta(days=1),
    )


_CSV_HEADERS = ("name", "phone", "need", "source", "status", "created", "follow_up")


class LeadTracker:
    """In-memory lead list with CSV round-trip and follow-up queries.

    Leads are matched by phone number, tolerant of ``+91`` / ``0``
    prefixes and spacing, so ``set_status("+91 98765 43210", ...)``
    finds a lead stored as ``9876543210``.
    """

    def __init__(self, leads: Iterable[Lead] | None = None) -> None:
        self._leads: list[Lead] = []
        for lead in leads or ():
            self.add(lead)

    def add(self, lead: Lead) -> Lead:
        """Add a lead and return it."""
        if not isinstance(lead, Lead):
            raise TypeError(f"lead must be a Lead, got {type(lead).__name__}.")
        self._leads.append(lead)
        return lead

    # Friendly alias.
    add_lead = add

    @property
    def leads(self) -> list[Lead]:
        """A copy of the tracked leads, in insertion order."""
        return list(self._leads)

    def __len__(self) -> int:
        return len(self._leads)

    def __iter__(self) -> Iterator[Lead]:
        return iter(self.leads)

    def find_by_phone(self, phone: str) -> Lead | None:
        """Return the first lead with this phone number, or ``None``."""
        key = _phone_key(phone)
        if not key:
            return None
        for lead in self._leads:
            if _phone_key(lead.phone) == key:
                return lead
        return None

    def set_status(self, phone: str, status: str) -> Lead:
        """Set the status of the (first) lead with ``phone``; return it.

        ``status`` must be one of :data:`ALLOWED_STATUSES`
        (case-insensitive). Raises :class:`ValueError` for a bad
        status and :class:`KeyError` if no lead has that phone.
        """
        normalised = str(status or "").strip().lower()
        if normalised not in ALLOWED_STATUSES:
            raise ValueError(
                f"Invalid status {status!r}. "
                f"Allowed statuses: {', '.join(ALLOWED_STATUSES)}."
            )
        lead = self.find_by_phone(phone)
        if lead is None:
            raise KeyError(f"No lead found with phone {phone!r}.")
        lead.status = normalised
        return lead

    def due_followups(self, today: DateLike | None = None) -> list[Lead]:
        """Leads whose follow-up date is today or past, oldest first.

        Closed leads (``done`` / ``lost``) are excluded; a booked or
        paid lead with a follow-up date still shows up (e.g. a review
        ask). ``today`` defaults to the real today.
        """
        today_date = date.today() if today is None else _coerce_date(today, "today")
        due = [
            lead
            for lead in self._leads
            if lead.follow_up is not None
            and lead.follow_up <= today_date
            and lead.status not in _CLOSED_STATUSES
        ]
        due.sort(key=lambda lead: (lead.follow_up, lead.created, lead.name.lower()))
        return due

    def to_csv(self) -> str:
        """Export all leads as CSV text (headers: name,phone,need,...).

        Dates are ISO ``YYYY-MM-DD``; an unscheduled follow-up is an
        empty cell. Round-trips through :meth:`from_csv`.
        """
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(_CSV_HEADERS)
        for lead in self._leads:
            writer.writerow([
                lead.name,
                lead.phone,
                lead.need,
                lead.source,
                lead.status,
                lead.created.isoformat(),
                lead.follow_up.isoformat() if lead.follow_up else "",
            ])
        return buffer.getvalue()

    @classmethod
    def from_csv(cls, text: str) -> "LeadTracker":
        """Build a tracker from CSV text as produced by :meth:`to_csv`.

        Header order/case is flexible and extra columns are ignored;
        ``name`` and ``phone`` headers are required. Blank lines are
        skipped. A malformed row (bad status or date) raises
        :class:`ValueError` naming the row, rather than silently
        dropping a lead. Empty text yields an empty tracker.
        """
        tracker = cls()
        if text is None or not str(text).strip():
            return tracker
        rows = list(csv.reader(io.StringIO(str(text).lstrip("\ufeff"))))
        if not rows:
            return tracker
        header = [cell.strip().lower().replace(" ", "_") for cell in rows[0]]
        columns = {
            name: header.index(name) for name in _CSV_HEADERS if name in header
        }
        if "name" not in columns or "phone" not in columns:
            raise ValueError(
                "Lead CSV must have at least name,phone headers; "
                f"got: {', '.join(header) or '(none)'}."
            )

        def cell(row: list[str], field_name: str) -> str:
            index = columns.get(field_name)
            if index is None or index >= len(row):
                return ""
            return row[index].strip()

        for offset, row in enumerate(rows[1:]):
            row_no = offset + 2
            if not row or all(not c.strip() for c in row):
                continue
            try:
                lead = Lead(
                    name=cell(row, "name"),
                    phone=cell(row, "phone"),
                    need=cell(row, "need"),
                    source=cell(row, "source") or "whatsapp",
                    status=cell(row, "status") or "new",
                    created=cell(row, "created") or date.today(),
                    follow_up=cell(row, "follow_up") or None,
                )
            except ValueError as exc:
                raise ValueError(f"Row {row_no}: {exc}") from None
            tracker.add(lead)
        return tracker
