"""UPI payment-link and WhatsApp link helpers for Indian small businesses.

Builds ``upi://pay`` deep links (the format UPI apps such as GPay, PhonePe
and Paytm understand, and the payload encoded in UPI QR codes), validates
UPI Virtual Payment Addresses (VPAs / UPI IDs), parses UPI links back into
their components, and builds ``wa.me`` click-to-chat links from Indian
mobile numbers.  Standard library only; QR rendering is optional and uses
a third-party library only if one is already installed.

Note: a UPI link only *requests* a payment.  Always confirm receipt in
your bank/UPI app before dispatching goods or marking an invoice paid.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Union
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

__all__ = [
    "QRCodeUnavailableError",
    "validate_vpa",
    "is_valid_vpa",
    "parse_vpa",
    "build_upi_link",
    "parse_upi_link",
    "normalise_indian_phone",
    "normalize_indian_phone",
    "build_whatsapp_link",
    "qr_svg",
]

# Username: letters/digits plus ".", "-" or "_", must start and end with an
# alphanumeric character, no consecutive dots.  Handle (bank/PSP suffix):
# starts with a letter, then letters/digits, at least two characters
# (e.g. "okhdfcbank", "paytm", "upi", "ybl").
_VPA_RE = re.compile(
    r"^(?P<username>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)"
    r"@(?P<handle>[A-Za-z][A-Za-z0-9]{1,63})$"
)

_TXN_REF_RE = re.compile(r"^[A-Za-z0-9._-]{1,35}$")

NumberLike = Union[int, float, str, Decimal]


class QRCodeUnavailableError(ImportError):
    """Raised when no QR library is installed for :func:`qr_svg`."""


# ---------------------------------------------------------------------------
# VPA (UPI ID) validation
# ---------------------------------------------------------------------------

def validate_vpa(vpa: object) -> bool:
    """Return True if *vpa* looks like a valid UPI ID, e.g. ``shop@okbank``.

    This is a structural check only — it cannot confirm that the VPA is
    registered or belongs to the intended payee.
    """
    if not isinstance(vpa, str):
        return False
    candidate = vpa.strip()
    if not candidate or len(candidate) > 320 or ".." in candidate:
        return False
    match = _VPA_RE.match(candidate)
    if match is None:
        return False
    # A bare number is fine (mobile-number VPAs are common), but a
    # one-character username is not a plausible VPA.
    return len(match.group("username")) >= 2


def is_valid_vpa(vpa: object) -> bool:
    """Alias for :func:`validate_vpa`."""
    return validate_vpa(vpa)


def parse_vpa(vpa: str) -> tuple[str, str]:
    """Split a valid VPA into ``(username, handle)``; raise if invalid."""
    if not validate_vpa(vpa):
        raise ValueError(f"invalid UPI ID (VPA): {vpa!r}")
    username, handle = vpa.strip().split("@", 1)
    return username, handle


# ---------------------------------------------------------------------------
# UPI deep links
# ---------------------------------------------------------------------------

def _validate_amount(amount: NumberLike) -> Decimal:
    if isinstance(amount, bool):
        raise ValueError("amount must be a number, not a boolean")
    if isinstance(amount, Decimal):
        value = amount
    elif isinstance(amount, int):
        value = Decimal(amount)
    elif isinstance(amount, float):
        value = Decimal(str(amount))
    elif isinstance(amount, str):
        cleaned = amount.strip().replace(",", "").replace("₹", "").strip()
        try:
            value = Decimal(cleaned)
        except InvalidOperation:
            raise ValueError(f"amount is not a valid number: {amount!r}") from None
    else:
        raise ValueError(f"amount must be a number, got {type(amount).__name__}")
    if not value.is_finite():
        raise ValueError("amount must be finite")
    if value <= 0:
        raise ValueError("amount must be greater than zero")
    # Reject more than 2 decimal places rather than silently rounding money.
    if value != value.quantize(Decimal("0.01")):
        raise ValueError("amount must have at most 2 decimal places (paise)")
    return value.quantize(Decimal("0.01"))


def build_upi_link(
    vpa: str,
    payee_name: str,
    amount: NumberLike | None = None,
    note: str | None = None,
    txn_ref: str | None = None,
    currency: str = "INR",
) -> str:
    """Build a ``upi://pay`` deep link.

    Args:
        vpa: Payee UPI ID, e.g. ``"myshop@okhdfcbank"``.
        payee_name: Display name shown in the payer's UPI app.
        amount: Optional amount in rupees; must be > 0 with at most
            2 decimal places.  Omit for an open-amount (payer-entered) link.
        note: Optional transaction note (``tn``).
        txn_ref: Optional merchant transaction reference (``tr``),
            up to 35 characters of letters/digits/``.``/``-``/``_``.
        currency: Only ``"INR"`` is supported by UPI.

    Returns:
        A URL-encoded link such as
        ``upi://pay?pa=myshop%40okhdfcbank&pn=My%20Shop&am=499.00&cu=INR``.
    """
    username, handle = parse_vpa(vpa)
    if not isinstance(payee_name, str) or not payee_name.strip():
        raise ValueError("payee_name must be a non-empty string")
    if not isinstance(currency, str) or currency.strip().upper() != "INR":
        raise ValueError("UPI payments support currency='INR' only")

    params: list[tuple[str, str]] = [
        ("pa", f"{username}@{handle}"),
        ("pn", payee_name.strip()),
    ]
    if amount is not None:
        params.append(("am", format(_validate_amount(amount), ".2f")))
    params.append(("cu", "INR"))
    if note is not None:
        if not isinstance(note, str) or not note.strip():
            raise ValueError("note must be a non-empty string when provided")
        params.append(("tn", note.strip()))
    if txn_ref is not None:
        if not isinstance(txn_ref, str) or not _TXN_REF_RE.match(txn_ref.strip()):
            raise ValueError(
                "txn_ref must be 1-35 characters of letters, digits, '.', '-' or '_'"
            )
        params.append(("tr", txn_ref.strip()))

    # quote (not quote_plus) so spaces become %20, as UPI apps expect.
    return "upi://pay?" + urlencode(params, quote_via=quote)


def parse_upi_link(link: str) -> dict:
    """Parse a ``upi://pay`` link into its components.

    Returns a dict with keys ``vpa``, ``payee_name``, ``amount``
    (:class:`~decimal.Decimal` or ``None``), ``currency``, ``note`` and
    ``txn_ref`` (the last two ``None`` when absent), plus ``params`` with
    every raw query parameter for anything FlowKaro does not model.

    Raises:
        ValueError: if the link is not a well-formed UPI pay link.
    """
    if not isinstance(link, str) or not link.strip():
        raise ValueError("UPI link must be a non-empty string")
    parts = urlsplit(link.strip())
    if parts.scheme.lower() != "upi":
        raise ValueError(f"not a UPI link (scheme {parts.scheme!r})")
    # Canonical form is upi://pay?... ; tolerate upi:pay?... as well.
    host_or_path = (parts.netloc or parts.path).strip("/").lower()
    if host_or_path != "pay":
        raise ValueError("only upi://pay links are supported")

    params = dict(parse_qsl(parts.query, keep_blank_values=True))
    vpa = params.get("pa", "")
    if not validate_vpa(vpa):
        raise ValueError(f"UPI link has a missing or invalid payee VPA: {vpa!r}")

    amount: Decimal | None = None
    if "am" in params and params["am"] != "":
        amount = _validate_amount(params["am"])

    currency = params.get("cu", "INR").upper()
    if currency != "INR":
        raise ValueError(f"unsupported UPI currency in link: {currency!r}")

    return {
        "vpa": vpa,
        "payee_name": params.get("pn") or None,
        "amount": amount,
        "currency": currency,
        "note": params.get("tn") or None,
        "txn_ref": params.get("tr") or None,
        "params": params,
    }


# ---------------------------------------------------------------------------
# WhatsApp click-to-chat links
# ---------------------------------------------------------------------------

def normalise_indian_phone(phone: Union[str, int]) -> str:
    """Normalise an Indian mobile number to ``91`` + 10 digits.

    Accepts forms such as ``"+91 98765 43210"``, ``"09876543210"``,
    ``"91-98765-43210"`` and bare ``"9876543210"``.  The 10-digit mobile
    number must start with 6, 7, 8 or 9.

    Raises:
        ValueError: if the input cannot be read as an Indian mobile number.
    """
    if isinstance(phone, bool) or not isinstance(phone, (str, int)):
        raise ValueError("phone must be a string or integer")
    cleaned = re.sub(r"[\s\-()]", "", str(phone).strip())
    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    if not cleaned.isdigit():
        raise ValueError(f"invalid phone number: {phone!r}")

    if len(cleaned) == 12 and cleaned.startswith("91"):
        national = cleaned[2:]
    elif len(cleaned) == 11 and cleaned.startswith("0"):
        national = cleaned[1:]
    elif len(cleaned) == 10:
        national = cleaned
    else:
        raise ValueError(
            f"not an Indian mobile number (expected 10 digits, optionally "
            f"prefixed with +91 or 0): {phone!r}"
        )

    if national[0] not in "6789":
        raise ValueError(
            f"Indian mobile numbers start with 6-9, got: {phone!r}"
        )
    return "91" + national


def normalize_indian_phone(phone: Union[str, int]) -> str:
    """American-spelling alias for :func:`normalise_indian_phone`."""
    return normalise_indian_phone(phone)


def build_whatsapp_link(
    phone: Union[str, int], message: str | None = None
) -> str:
    """Build a ``https://wa.me/91...`` click-to-chat link.

    *phone* is normalised with :func:`normalise_indian_phone`.  When
    *message* is given it is URL-encoded into the ``text`` parameter so
    WhatsApp opens with the message pre-filled (the user still presses
    send).
    """
    number = normalise_indian_phone(phone)
    link = f"https://wa.me/{number}"
    if message is not None:
        if not isinstance(message, str):
            raise ValueError("message must be a string when provided")
        if message:
            link += "?text=" + quote(message)
    return link


# ---------------------------------------------------------------------------
# Optional QR rendering
# ---------------------------------------------------------------------------

def qr_svg(data: str) -> str:
    """Render *data* (e.g. a UPI link) as an SVG QR code string.

    This is the one optional-dependency feature in the module: it uses
    ``segno`` or ``qrcode`` if either is installed and raises
    :class:`QRCodeUnavailableError` (a subclass of :class:`ImportError`)
    with an install hint otherwise.  FlowKaro itself stays dependency-free.
    """
    if not isinstance(data, str) or not data:
        raise ValueError("qr_svg data must be a non-empty string")

    try:
        import segno  # type: ignore[import-not-found]
    except ImportError:
        segno = None
    if segno is not None:
        import io

        buffer = io.BytesIO()
        segno.make(data, error="m").save(buffer, kind="svg", scale=6)
        return buffer.getvalue().decode("utf-8")

    try:
        import qrcode  # type: ignore[import-not-found]
        from qrcode.image.svg import SvgImage  # type: ignore[import-not-found]
    except ImportError:
        raise QRCodeUnavailableError(
            "qr_svg needs a QR library: install one with "
            "'pip install segno' (or 'pip install qrcode'), or render the "
            "UPI link with any QR generator — the link itself is the payload."
        ) from None

    import io

    image = qrcode.make(data, image_factory=SvgImage)
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue().decode("utf-8")
