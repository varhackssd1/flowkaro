"""GST helpers for Indian small businesses.

This module provides GSTIN format/checksum validation, simple CGST/SGST vs
IGST arithmetic, Indian-format currency/amount-in-words helpers, and a
printable HTML invoice renderer.  It uses only the Python standard library
and performs all money arithmetic with :class:`decimal.Decimal`.

Disclaimer
----------
This is a calculation/formatting utility, **not tax advice and not GST
filing software**.  It does not determine the correct GST rate, HSN/SAC
classification, place of supply, eligibility for any scheme, or any filing
obligation.  Verify tax treatment with a qualified tax professional and the
official GST portal before issuing invoices or filing returns.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Iterable, Mapping, Union

__all__ = [
    "STATE_CODES",
    "GSTINInfo",
    "LineItem",
    "CalculatedLine",
    "TaxCalculation",
    "Invoice",
    "compute_gstin_checksum",
    "validate_gstin",
    "is_valid_gstin",
    "parse_gstin",
    "extract_pan",
    "extract_state_code",
    "state_name_for_code",
    "get_state_name",
    "resolve_state_code",
    "calculate_tax",
    "render_invoice_html",
    "amount_in_words_indian",
    "format_inr",
]

# GST state codes.  28 is the erstwhile (pre-bifurcation) Andhra Pradesh
# code; the current Andhra Pradesh code is 37 and Telangana is 36.
STATE_CODES: dict[str, str] = {
    "01": "Jammu and Kashmir",
    "02": "Himachal Pradesh",
    "03": "Punjab",
    "04": "Chandigarh",
    "05": "Uttarakhand",
    "06": "Haryana",
    "07": "Delhi",
    "08": "Rajasthan",
    "09": "Uttar Pradesh",
    "10": "Bihar",
    "11": "Sikkim",
    "12": "Arunachal Pradesh",
    "13": "Nagaland",
    "14": "Manipur",
    "15": "Mizoram",
    "16": "Tripura",
    "17": "Meghalaya",
    "18": "Assam",
    "19": "West Bengal",
    "20": "Jharkhand",
    "21": "Odisha",
    "22": "Chhattisgarh",
    "23": "Madhya Pradesh",
    "24": "Gujarat",
    "25": "Daman and Diu",
    "26": "Dadra and Nagar Haveli",
    "27": "Maharashtra",
    "28": "Andhra Pradesh (erstwhile)",
    "29": "Karnataka",
    "30": "Goa",
    "31": "Lakshadweep",
    "32": "Kerala",
    "33": "Tamil Nadu",
    "34": "Puducherry",
    "35": "Andaman and Nicobar Islands",
    "36": "Telangana",
    "37": "Andhra Pradesh",
    "38": "Ladakh",
    # Special codes that also appear in the GST system.
    "97": "Other Territory",
    "99": "Centre Jurisdiction",
}

# 2-digit state code, 10-char PAN (5 letters, 4 digits, 1 letter),
# 1 entity/registration character, literal "Z", 1 checksum character.
_GSTIN_RE = re.compile(
    r"^(?P<state>[0-9]{2})"
    r"(?P<pan>[A-Z]{5}[0-9]{4}[A-Z])"
    r"(?P<entity>[1-9A-Z])"
    r"Z"
    r"(?P<checksum>[0-9A-Z])$"
)

_CHECKSUM_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_PAISE = Decimal("0.01")

NumberLike = Union[int, float, str, Decimal]


def _to_decimal(value: NumberLike, field_name: str) -> Decimal:
    """Convert *value* to Decimal without binary-float surprises."""
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a number, not a boolean")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, int):
        result = Decimal(value)
    elif isinstance(value, float):
        # str(float) gives the human-intended value (0.1 -> "0.1").
        result = Decimal(str(value))
    elif isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("₹", "").strip()
        if not cleaned:
            raise ValueError(f"{field_name} must not be empty")
        try:
            result = Decimal(cleaned)
        except InvalidOperation:
            raise ValueError(f"{field_name} is not a valid number: {value!r}") from None
    else:
        raise ValueError(f"{field_name} must be a number, got {type(value).__name__}")
    if not result.is_finite():
        raise ValueError(f"{field_name} must be finite")
    return result


def _round_paise(value: Decimal) -> Decimal:
    return value.quantize(_PAISE, rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# GSTIN validation
# ---------------------------------------------------------------------------

def compute_gstin_checksum(first_fourteen: str) -> str:
    """Return the GSTIN checksum character for the first 14 characters.

    Implements the GSTN mod-36 algorithm: each character's code point
    (0-9 -> 0-9, A-Z -> 10-35) is multiplied by a factor alternating
    1, 2, 1, 2, ... starting with 1; the quotient and remainder of each
    product divided by 36 are summed; the checksum is the character whose
    code point is ``(36 - (sum mod 36)) mod 36``.
    """
    if not isinstance(first_fourteen, str):
        raise ValueError("GSTIN prefix must be a string")
    prefix = first_fourteen.strip().upper()
    if len(prefix) != 14:
        raise ValueError(
            f"GSTIN prefix must be exactly 14 characters, got {len(prefix)}"
        )
    total = 0
    factor = 1
    for char in prefix:
        try:
            code_point = _CHECKSUM_ALPHABET.index(char)
        except ValueError:
            raise ValueError(
                f"invalid character in GSTIN prefix: {char!r}"
            ) from None
        product = code_point * factor
        total += product // 36 + product % 36
        factor = 2 if factor == 1 else 1
    return _CHECKSUM_ALPHABET[(36 - (total % 36)) % 36]


def validate_gstin(gstin: object, *, verify_checksum: bool = True) -> bool:
    """Return True if *gstin* is a structurally valid GSTIN.

    Checks the 15-character format (state code + PAN + entity + ``Z`` +
    checksum), that the state code is a known GST state code, and — unless
    ``verify_checksum`` is False — that the mod-36 checksum character is
    correct.  Surrounding whitespace and lower-case input are tolerated.
    This validates structure only; it cannot confirm that a GSTIN is
    registered or active.
    """
    if not isinstance(gstin, str):
        return False
    candidate = gstin.strip().upper()
    match = _GSTIN_RE.match(candidate)
    if match is None:
        return False
    if match.group("state") not in STATE_CODES:
        return False
    if verify_checksum:
        return compute_gstin_checksum(candidate[:14]) == candidate[14]
    return True


def is_valid_gstin(gstin: object, *, verify_checksum: bool = True) -> bool:
    """Alias for :func:`validate_gstin`."""
    return validate_gstin(gstin, verify_checksum=verify_checksum)


@dataclass(frozen=True)
class GSTINInfo:
    """The components of a parsed GSTIN."""

    gstin: str
    state_code: str
    state_name: str
    pan: str
    entity_code: str
    checksum: str


def parse_gstin(gstin: str) -> GSTINInfo:
    """Parse and fully validate *gstin*, returning its components.

    Raises:
        ValueError: if the GSTIN is malformed or its checksum is wrong.
    """
    if not isinstance(gstin, str):
        raise ValueError("GSTIN must be a string")
    candidate = gstin.strip().upper()
    match = _GSTIN_RE.match(candidate)
    if match is None:
        raise ValueError(
            "invalid GSTIN format: expected 2-digit state code, 10-character "
            "PAN, entity character, 'Z' and checksum character"
        )
    state_code = match.group("state")
    if state_code not in STATE_CODES:
        raise ValueError(f"unknown GST state code in GSTIN: {state_code!r}")
    expected = compute_gstin_checksum(candidate[:14])
    if expected != candidate[14]:
        raise ValueError(
            f"GSTIN checksum mismatch: expected {expected!r}, "
            f"got {candidate[14]!r}"
        )
    return GSTINInfo(
        gstin=candidate,
        state_code=state_code,
        state_name=STATE_CODES[state_code],
        pan=match.group("pan"),
        entity_code=match.group("entity"),
        checksum=match.group("checksum"),
    )


def extract_pan(gstin: str) -> str:
    """Return the PAN embedded in a valid GSTIN."""
    return parse_gstin(gstin).pan


def extract_state_code(gstin: str) -> str:
    """Return the 2-digit GST state code embedded in a valid GSTIN."""
    return parse_gstin(gstin).state_code


def state_name_for_code(state_code: Union[str, int]) -> str:
    """Return the state/UT name for a GST state code (``"27"`` or ``27``)."""
    code = _normalise_state_code(state_code)
    try:
        return STATE_CODES[code]
    except KeyError:
        raise ValueError(f"unknown GST state code: {state_code!r}") from None


def get_state_name(state_code: Union[str, int]) -> str:
    """Alias for :func:`state_name_for_code`."""
    return state_name_for_code(state_code)


def _normalise_state_code(state_code: Union[str, int]) -> str:
    if isinstance(state_code, bool):
        raise ValueError("state code must be a 2-digit code or state name")
    if isinstance(state_code, int):
        return f"{state_code:02d}"
    if isinstance(state_code, str):
        cleaned = state_code.strip()
        if cleaned.isdigit():
            return cleaned.zfill(2)
    raise ValueError(f"invalid GST state code: {state_code!r}")


def resolve_state_code(state: Union[str, int]) -> str:
    """Resolve a state given as a code (``"27"``/``27``) or name to its code.

    Name matching is case-insensitive and ignores extra whitespace, so
    ``"maharashtra"``, ``"27"`` and ``27`` all resolve to ``"27"``.
    """
    if isinstance(state, int) and not isinstance(state, bool):
        code = _normalise_state_code(state)
        if code in STATE_CODES:
            return code
        raise ValueError(f"unknown GST state code: {state!r}")
    if isinstance(state, str):
        cleaned = " ".join(state.strip().split())
        if cleaned.isdigit():
            code = cleaned.zfill(2)
            if code in STATE_CODES:
                return code
            raise ValueError(f"unknown GST state code: {state!r}")
        lowered = cleaned.lower()
        for code, name in STATE_CODES.items():
            if name.lower() == lowered:
                return code
        # Friendly aliases people actually type.
        aliases = {
            "nct of delhi": "07",
            "j&k": "01",
            "jammu & kashmir": "01",
            "orissa": "21",
            "uttaranchal": "05",
            "pondicherry": "34",
        }
        if lowered in aliases:
            return aliases[lowered]
    raise ValueError(f"unknown state: {state!r}")


# ---------------------------------------------------------------------------
# Indian currency formatting and amount in words
# ---------------------------------------------------------------------------

def format_inr(amount: NumberLike, *, symbol: bool = True) -> str:
    """Format *amount* with Indian digit grouping, e.g. ``₹1,23,456.50``.

    The value is rounded to paise (half-up).  Negative amounts render as
    ``-₹1,234.00``.  Pass ``symbol=False`` to omit the rupee sign.
    """
    value = _round_paise(_to_decimal(amount, "amount"))
    sign = "-" if value < 0 else ""
    value = abs(value)
    rupees = int(value)
    paise = int((value - rupees) * 100)

    digits = str(rupees)
    if len(digits) <= 3:
        grouped = digits
    else:
        head, tail = digits[:-3], digits[-3:]
        parts: list[str] = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        grouped = ",".join(parts + [tail])

    prefix = "₹" if symbol else ""
    return f"{sign}{prefix}{grouped}.{paise:02d}"


_ONES = [
    "Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight",
    "Nine", "Ten", "Eleven", "Twelve", "Thirteen", "Fourteen", "Fifteen",
    "Sixteen", "Seventeen", "Eighteen", "Nineteen",
]
_TENS = [
    "", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy",
    "Eighty", "Ninety",
]


def _words_below_hundred(number: int) -> str:
    if number < 20:
        return _ONES[number]
    tens, ones = divmod(number, 10)
    if ones:
        return f"{_TENS[tens]} {_ONES[ones]}"
    return _TENS[tens]


def _words_below_thousand(number: int) -> str:
    hundreds, rest = divmod(number, 100)
    parts: list[str] = []
    if hundreds:
        parts.append(f"{_ONES[hundreds]} Hundred")
    if rest:
        parts.append(_words_below_hundred(rest))
    return " ".join(parts)


def _indian_words(number: int) -> str:
    """Words for a positive integer in the Indian (lakh/crore) system."""
    if number >= 10_000_000:  # one crore
        crore, rest = divmod(number, 10_000_000)
        parts = [f"{_indian_words(crore)} Crore"]
        if rest:
            parts.append(_indian_words(rest))
        return " ".join(parts)
    if number >= 100_000:  # one lakh
        lakh, rest = divmod(number, 100_000)
        parts = [f"{_words_below_hundred(lakh)} Lakh"]
        if rest:
            parts.append(_indian_words(rest))
        return " ".join(parts)
    if number >= 1_000:
        thousand, rest = divmod(number, 1_000)
        parts = [f"{_words_below_hundred(thousand)} Thousand"]
        if rest:
            parts.append(_words_below_thousand(rest))
        return " ".join(parts)
    return _words_below_thousand(number)


def amount_in_words_indian(amount: NumberLike) -> str:
    """Return *amount* in words using the Indian numbering system.

    Examples:
        >>> amount_in_words_indian("123456.50")
        'One Lakh Twenty Three Thousand Four Hundred Fifty Six Rupees and Fifty Paise Only'
        >>> amount_in_words_indian(0)
        'Zero Rupees Only'
        >>> amount_in_words_indian("0.50")
        'Fifty Paise Only'

    The amount is rounded to paise (half-up) before conversion.
    Negative amounts raise :class:`ValueError`.
    """
    value = _round_paise(_to_decimal(amount, "amount"))
    if value < 0:
        raise ValueError("amount_in_words_indian does not accept negative amounts")
    rupees = int(value)
    paise = int((value - rupees) * 100)

    if rupees == 0 and paise == 0:
        return "Zero Rupees Only"
    if rupees == 0:
        paise_word = "Paisa" if paise == 1 else "Paise"
        return f"{_words_below_hundred(paise)} {paise_word} Only"

    rupee_word = "Rupee" if rupees == 1 else "Rupees"
    result = f"{_indian_words(rupees)} {rupee_word}"
    if paise:
        paise_word = "Paisa" if paise == 1 else "Paise"
        result += f" and {_words_below_hundred(paise)} {paise_word}"
    return result + " Only"


# ---------------------------------------------------------------------------
# Tax calculation
# ---------------------------------------------------------------------------

@dataclass
class LineItem:
    """One invoice line: description, quantity, unit rate and GST rate %."""

    description: str
    qty: Decimal
    rate: Decimal
    gst_rate: Decimal
    hsn: str | None = None

    def __init__(
        self,
        description: str,
        qty: NumberLike = 1,
        rate: NumberLike = 0,
        gst_rate: NumberLike = 0,
        hsn: str | None = None,
    ) -> None:
        if not isinstance(description, str) or not description.strip():
            raise ValueError("line item description must be a non-empty string")
        self.description = description.strip()
        self.qty = _to_decimal(qty, "qty")
        self.rate = _to_decimal(rate, "rate")
        self.gst_rate = _to_decimal(gst_rate, "gst_rate")
        if self.qty <= 0:
            raise ValueError("qty must be greater than zero")
        if self.rate < 0:
            raise ValueError("rate must not be negative")
        if self.gst_rate < 0 or self.gst_rate > 100:
            raise ValueError("gst_rate must be between 0 and 100 (percent)")
        self.hsn = str(hsn).strip() if hsn is not None and str(hsn).strip() else None

    @property
    def quantity(self) -> Decimal:
        return self.qty

    @property
    def taxable_amount(self) -> Decimal:
        return _round_paise(self.qty * self.rate)


@dataclass(frozen=True)
class CalculatedLine:
    """A line item with its computed tax breakup (all amounts in rupees)."""

    item: LineItem
    taxable_amount: Decimal
    cgst: Decimal
    sgst: Decimal
    igst: Decimal
    total_tax: Decimal
    line_total: Decimal


@dataclass(frozen=True)
class TaxCalculation:
    """Result of :func:`calculate_tax`: per-line detail plus totals."""

    lines: tuple[CalculatedLine, ...]
    seller_state_code: str
    buyer_state_code: str
    is_intra_state: bool
    taxable_total: Decimal
    cgst_total: Decimal
    sgst_total: Decimal
    igst_total: Decimal
    total_tax: Decimal
    grand_total: Decimal

    # Readable aliases.
    @property
    def subtotal(self) -> Decimal:
        return self.taxable_total

    @property
    def total(self) -> Decimal:
        return self.grand_total


def _coerce_line_item(item: object) -> LineItem:
    if isinstance(item, LineItem):
        return item
    if isinstance(item, Mapping):
        try:
            return LineItem(
                description=item["description"],
                qty=item.get("qty", item.get("quantity", 1)),
                rate=item.get("rate", item.get("price", 0)),
                gst_rate=item.get("gst_rate", item.get("tax_rate", 0)),
                hsn=item.get("hsn"),
            )
        except KeyError as exc:
            raise ValueError(f"line item mapping is missing {exc}") from None
    raise ValueError(
        "line items must be LineItem instances or mappings, "
        f"got {type(item).__name__}"
    )


def calculate_tax(
    items: Iterable[LineItem | Mapping[str, object]],
    seller_state: Union[str, int],
    buyer_state: Union[str, int],
) -> TaxCalculation:
    """Calculate GST for *items* between a seller state and a buyer state.

    States may be GST codes (``"27"``) or names (``"Maharashtra"``).
    Same-state supplies split the tax into CGST + SGST; different-state
    supplies charge IGST.  Taxable value and tax are rounded to paise
    (half-up) per line; for intra-state lines CGST is half the rounded tax
    and SGST takes the remainder, so CGST + SGST always equals the line tax
    exactly.

    This is arithmetic only — choosing the correct rate, HSN and place of
    supply remains the seller's responsibility.
    """
    seller_code = resolve_state_code(seller_state)
    buyer_code = resolve_state_code(buyer_state)
    intra = seller_code == buyer_code

    calculated: list[CalculatedLine] = []
    for raw_item in items:
        item = _coerce_line_item(raw_item)
        taxable = item.taxable_amount
        tax = _round_paise(taxable * item.gst_rate / Decimal(100))
        if intra:
            cgst = _round_paise(tax / 2)
            sgst = tax - cgst
            igst = Decimal("0.00")
        else:
            cgst = Decimal("0.00")
            sgst = Decimal("0.00")
            igst = tax
        calculated.append(
            CalculatedLine(
                item=item,
                taxable_amount=taxable,
                cgst=cgst,
                sgst=sgst,
                igst=igst,
                total_tax=tax,
                line_total=taxable + tax,
            )
        )

    if not calculated:
        raise ValueError("at least one line item is required")

    taxable_total = sum((line.taxable_amount for line in calculated), Decimal("0.00"))
    cgst_total = sum((line.cgst for line in calculated), Decimal("0.00"))
    sgst_total = sum((line.sgst for line in calculated), Decimal("0.00"))
    igst_total = sum((line.igst for line in calculated), Decimal("0.00"))
    total_tax = cgst_total + sgst_total + igst_total
    return TaxCalculation(
        lines=tuple(calculated),
        seller_state_code=seller_code,
        buyer_state_code=buyer_code,
        is_intra_state=intra,
        taxable_total=taxable_total,
        cgst_total=cgst_total,
        sgst_total=sgst_total,
        igst_total=igst_total,
        total_tax=total_tax,
        grand_total=taxable_total + total_tax,
    )


# ---------------------------------------------------------------------------
# Invoice model and HTML rendering
# ---------------------------------------------------------------------------

@dataclass
class Invoice:
    """A simple GST invoice.

    ``seller_state``/``buyer_state`` may be omitted when the corresponding
    GSTIN is supplied, in which case the state is taken from the GSTIN.
    ``items`` accepts :class:`LineItem` objects or plain mappings with
    ``description``/``qty``/``rate``/``gst_rate``/``hsn`` keys.
    """

    invoice_number: str
    seller_name: str
    seller_gstin: str
    items: list[LineItem] = field(default_factory=list)
    invoice_date: date | str | None = None
    seller_address: str = ""
    buyer_name: str = ""
    buyer_gstin: str | None = None
    buyer_address: str = ""
    seller_state: Union[str, int, None] = None
    buyer_state: Union[str, int, None] = None
    notes: str | None = None

    def __post_init__(self) -> None:
        if not str(self.invoice_number).strip():
            raise ValueError("invoice_number must not be empty")
        if not str(self.seller_name).strip():
            raise ValueError("seller_name must not be empty")
        # Validates format + checksum; also normalises case/whitespace.
        self.seller_gstin = parse_gstin(self.seller_gstin).gstin
        if self.buyer_gstin:
            self.buyer_gstin = parse_gstin(self.buyer_gstin).gstin
        else:
            self.buyer_gstin = None
        self.items = [_coerce_line_item(item) for item in self.items]
        if not self.items:
            raise ValueError("invoice must contain at least one line item")
        if isinstance(self.invoice_date, str):
            try:
                self.invoice_date = date.fromisoformat(self.invoice_date.strip())
            except ValueError:
                raise ValueError(
                    "invoice_date string must be ISO format (YYYY-MM-DD)"
                ) from None
        elif self.invoice_date is None:
            self.invoice_date = date.today()

    @property
    def business_name(self) -> str:
        return self.seller_name

    @property
    def seller_state_code(self) -> str:
        if self.seller_state is not None:
            return resolve_state_code(self.seller_state)
        return extract_state_code(self.seller_gstin)

    @property
    def buyer_state_code(self) -> str:
        if self.buyer_state is not None:
            return resolve_state_code(self.buyer_state)
        if self.buyer_gstin:
            return extract_state_code(self.buyer_gstin)
        # Unregistered buyer with no stated place of supply: treat the
        # supply as intra-state (seller's state).  Callers who know the
        # place of supply should pass buyer_state explicitly.
        return self.seller_state_code

    def calculate(self) -> TaxCalculation:
        """Return the tax calculation for this invoice."""
        return calculate_tax(
            self.items, self.seller_state_code, self.buyer_state_code
        )

    @property
    def totals(self) -> TaxCalculation:
        return self.calculate()

    def render_html(self) -> str:
        return render_invoice_html(self)


def _fmt_qty(qty: Decimal) -> str:
    normalised = qty.normalize()
    return format(normalised, "f")


def _fmt_rate(rate: Decimal) -> str:
    normalised = rate.normalize()
    return format(normalised, "f")


def render_invoice_html(invoice: Invoice) -> str:
    """Render *invoice* as a clean, printable, self-contained HTML string.

    All user-supplied text is HTML-escaped.  The page uses inline CSS only
    (no external assets), so it can be saved, emailed or printed to PDF
    as-is.
    """
    if not isinstance(invoice, Invoice):
        raise ValueError("render_invoice_html expects an Invoice instance")
    calc = invoice.calculate()
    esc = html.escape

    rows: list[str] = []
    for index, line in enumerate(calc.lines, start=1):
        item = line.item
        rows.append(
            "<tr>"
            f"<td class='num'>{index}</td>"
            f"<td>{esc(item.description)}</td>"
            f"<td>{esc(item.hsn or '—')}</td>"
            f"<td class='num'>{_fmt_qty(item.qty)}</td>"
            f"<td class='num'>{format_inr(item.rate, symbol=False)}</td>"
            f"<td class='num'>{format_inr(line.taxable_amount, symbol=False)}</td>"
            f"<td class='num'>{_fmt_rate(item.gst_rate)}%</td>"
            f"<td class='num'>{format_inr(line.total_tax, symbol=False)}</td>"
            f"<td class='num'>{format_inr(line.line_total, symbol=False)}</td>"
            "</tr>"
        )

    if calc.is_intra_state:
        tax_rows = (
            f"<tr><td>CGST</td><td class='num'>"
            f"{format_inr(calc.cgst_total, symbol=False)}</td></tr>"
            f"<tr><td>SGST</td><td class='num'>"
            f"{format_inr(calc.sgst_total, symbol=False)}</td></tr>"
        )
    else:
        tax_rows = (
            f"<tr><td>IGST</td><td class='num'>"
            f"{format_inr(calc.igst_total, symbol=False)}</td></tr>"
        )

    seller_state = state_name_for_code(calc.seller_state_code)
    buyer_state = state_name_for_code(calc.buyer_state_code)
    invoice_date = (
        invoice.invoice_date.isoformat()
        if isinstance(invoice.invoice_date, date)
        else str(invoice.invoice_date)
    )

    buyer_block = ""
    if invoice.buyer_name or invoice.buyer_gstin or invoice.buyer_address:
        buyer_lines = [f"<strong>{esc(invoice.buyer_name)}</strong>"] if invoice.buyer_name else []
        if invoice.buyer_address:
            buyer_lines.append(esc(invoice.buyer_address))
        if invoice.buyer_gstin:
            buyer_lines.append(f"GSTIN: {esc(invoice.buyer_gstin)}")
        buyer_lines.append(f"Place of supply: {esc(buyer_state)} ({calc.buyer_state_code})")
        buyer_block = (
            "<div class='party'><h3>Billed To</h3>"
            + "<br>".join(buyer_lines)
            + "</div>"
        )

    notes_block = (
        f"<p class='notes'>{esc(invoice.notes)}</p>" if invoice.notes else ""
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Invoice {esc(str(invoice.invoice_number))} — {esc(invoice.seller_name)}</title>
<style>
  body {{ font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
         color: #1a1a1a; margin: 2rem auto; max-width: 820px; padding: 0 1rem; }}
  header {{ display: flex; justify-content: space-between; align-items: flex-start;
            border-bottom: 2px solid #1a1a1a; padding-bottom: 1rem; }}
  h1 {{ margin: 0 0 .25rem; font-size: 1.5rem; }}
  h2 {{ margin: 0; font-size: 1.1rem; text-transform: uppercase; letter-spacing: .05em; }}
  h3 {{ margin: 0 0 .35rem; font-size: .8rem; text-transform: uppercase; color: #555; }}
  .meta {{ text-align: right; font-size: .9rem; line-height: 1.5; }}
  .parties {{ display: flex; gap: 2rem; margin: 1.25rem 0; font-size: .95rem; line-height: 1.5; }}
  table {{ width: 100%; border-collapse: collapse; font-size: .92rem; }}
  th, td {{ border: 1px solid #ccc; padding: .45rem .55rem; text-align: left; }}
  th {{ background: #f2f2f2; }}
  td.num, th.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .totals {{ width: 300px; margin: 1rem 0 0 auto; }}
  .totals td {{ border: none; border-bottom: 1px solid #e0e0e0; }}
  .totals .grand td {{ border-top: 2px solid #1a1a1a; border-bottom: none;
                        font-weight: 700; font-size: 1.05rem; }}
  .words {{ margin-top: 1rem; font-size: .95rem; }}
  .notes {{ color: #444; font-size: .9rem; }}
  footer {{ margin-top: 2rem; color: #777; font-size: .78rem; }}
  @media print {{ body {{ margin: 0; }} }}
</style>
</head>
<body>
<header>
  <div>
    <h1>{esc(invoice.seller_name)}</h1>
    {f"<div>{esc(invoice.seller_address)}</div>" if invoice.seller_address else ""}
    <div>GSTIN: {esc(invoice.seller_gstin)}</div>
    <div>{esc(seller_state)} ({calc.seller_state_code})</div>
  </div>
  <div class="meta">
    <h2>Tax Invoice</h2>
    <div>Invoice No: {esc(str(invoice.invoice_number))}</div>
    <div>Date: {esc(invoice_date)}</div>
  </div>
</header>
<div class="parties">{buyer_block}</div>
<table>
  <thead>
    <tr>
      <th class="num">#</th><th>Description</th><th>HSN/SAC</th>
      <th class="num">Qty</th><th class="num">Rate (₹)</th>
      <th class="num">Taxable (₹)</th><th class="num">GST</th>
      <th class="num">Tax (₹)</th><th class="num">Amount (₹)</th>
    </tr>
  </thead>
  <tbody>
    {''.join(rows)}
  </tbody>
</table>
<table class="totals">
  <tr><td>Taxable Value</td><td class="num">{format_inr(calc.taxable_total, symbol=False)}</td></tr>
  {tax_rows}
  <tr class="grand"><td>Total</td><td class="num">{format_inr(calc.grand_total)}</td></tr>
</table>
<p class="words"><strong>Amount in words:</strong> {esc(amount_in_words_indian(calc.grand_total))}</p>
{notes_block}
<footer>Generated with FlowKaro. This invoice layout is a formatting aid only
and is not tax advice or a GST filing.</footer>
</body>
</html>"""
