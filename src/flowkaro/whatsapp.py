"""WhatsApp message templates for Indian small businesses.

This module ships FlowKaro's 30 ready-to-use Hinglish templates
(universal / clinic / salon / coaching) as data, plus small helpers to
render them and to build ``wa.me`` click-to-chat links.

Official WhatsApp Business features only
----------------------------------------
These templates are meant for the official WhatsApp Business app
features: Greeting and Away messages, Quick Replies, Labels and the
Catalogue, and for one-to-one replies a business sends itself. They are
**not** for bulk messaging, spam, or unofficial automation/bots --
that risks getting the business number banned and annoys customers.
Send a message only to people who contacted you or clearly expect to
hear from you.

Example (synthetic data)::

    >>> from flowkaro.whatsapp import render, wa_link
    >>> msg = render("universal_greeting", business="Sharma Salon")
    >>> wa_link("98765 43210", msg).startswith("https://wa.me/919876543210")
    True

Standard library only.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass
from urllib.parse import quote

__all__ = [
    "Template",
    "TEMPLATES",
    "CATEGORIES",
    "list_templates",
    "get_template",
    "render",
    "normalise_indian_phone",
    "normalize_indian_phone",
    "wa_link",
    "build_whatsapp_link",
]

#: Valid template categories, in display order.
CATEGORIES = ("universal", "clinic", "salon", "coaching")


@dataclass(frozen=True)
class Template:
    """One WhatsApp message template.

    ``body`` uses ``{placeholder}`` markers (converted from the
    ``[brackets]`` in the original FlowKaro templates pack). Fill them
    with :func:`render`.
    """

    id: str
    category: str
    title: str
    body: str

    @property
    def placeholders(self) -> tuple[str, ...]:
        """Placeholder names in ``body``, in order of first appearance."""
        seen: list[str] = []
        for _literal, field, _spec, _conv in string.Formatter().parse(self.body):
            if field and field not in seen:
                seen.append(field)
        return tuple(seen)

    def render(self, **values: object) -> str:
        """Render this template; see :func:`render`."""
        return render(self, **values)


def _t(id_: str, category: str, title: str, body: str) -> Template:
    return Template(id=id_, category=category, title=title, body=body)


# The 30 templates from FlowKaro's WhatsApp Templates Pack.
# [brackets] in the pack became {placeholders}; repeated or ambiguous
# brackets (e.g. three [X] prices in the salon price list) got distinct
# placeholder names. Wording is otherwise unchanged.
_TEMPLATE_LIST: tuple[Template, ...] = (
    # -- Universal (10) -------------------------------------------------
    _t(
        "universal_greeting", "universal", "Greeting",
        "Namaste 🙏 {business} mein swagat hai. Aapko kya chahiye? "
        "Price / Timing / Booking — bas likh dijiye, hum turant reply karenge.",
    ),
    _t(
        "universal_away", "universal", "Away",
        "Dhanyavaad message ke liye. Hum abhi band hain, timing {timing} hai. "
        "Subah sabse pehle aapko reply milega.",
    ),
    _t(
        "universal_price_enquiry", "universal", "Price enquiry",
        "{service} ki price ₹{price} se start hai. Exact price ke liye "
        "bataiye aapko kya chahiye, main details bhejta/bhejti hoon.",
    ),
    _t(
        "universal_location", "universal", "Location",
        "Hum yahan hain: {maps_link}. Parking available hai. "
        "Aane se pehle call kar lijiye: {phone_number}.",
    ),
    _t(
        "universal_payment", "universal", "Payment",
        "Payment UPI par kar sakte hain: {upi_id}. "
        "Screenshot bhej dijiye, booking confirm ho jayegi.",
    ),
    _t(
        "universal_follow_up", "universal", "Follow-up (Day 2)",
        "Namaste, kal aapne {service} ke baare mein poocha tha. "
        "Koi doubt ho to bataiye, main help kar deta/deti hoon.",
    ),
    _t(
        "universal_thank_you", "universal", "Thank you",
        "Dhanyavaad 🙏 Aapka kaam ho gaya. Kuch aur chahiye ho to "
        "yahi message kar dijiye.",
    ),
    _t(
        "universal_review_ask", "universal", "Review ask",
        "Aapka experience kaisa raha? 2 line Google par likh denge to "
        "bahut help hogi: {review_link}",
    ),
    _t(
        "universal_offer", "universal", "Offer",
        "Is hafte {service} par {discount_percent}% off hai, sirf {date} tak. "
        "Booking ke liye 'BOOK' likhiye.",
    ),
    _t(
        "universal_complaint", "universal", "Complaint",
        "Sorry aapko dikkat hui 🙏 Detail bataiye, main abhi check karke "
        "solution deta/deti hoon.",
    ),
    # -- Clinics (7) ----------------------------------------------------
    _t(
        "clinic_appointment", "clinic", "Appointment",
        "Appointment ke liye naam + problem bataiye. Aaj ke slots: {times}. "
        "Kaunsa time theek rahega?",
    ),
    _t(
        "clinic_confirm", "clinic", "Confirm",
        "Confirm ✅ {name} ji, {date} {time} par Dr {doctor} ke saath "
        "appointment fix hai. 10 min pehle aa jaiyega.",
    ),
    _t(
        "clinic_reminder", "clinic", "Reminder",
        "Reminder: kal {time} par aapki appointment hai. Aana mushkil ho to "
        "bataiye, reschedule kar denge.",
    ),
    _t(
        "clinic_report_ready", "clinic", "Report ready",
        "Aapki report ready hai. Clinic se collect kar sakte hain ya "
        "PDF yahi bhej dun?",
    ),
    _t(
        "clinic_fees", "clinic", "Fees",
        "Consultation fees ₹{fees} hai. Tests alag se hote hain, "
        "doctor dekh kar batayenge.",
    ),
    _t(
        "clinic_emergency_disclaimer", "clinic", "Emergency disclaimer",
        "Emergency ho to turant {emergency_contact} par sampark karein. "
        "Ye number appointment ke liye hai.",
    ),
    _t(
        "clinic_follow_up_visit", "clinic", "Follow-up visit",
        "Doctor ne {days} din baad follow-up bola tha. "
        "Slot book kar dun {date} ko?",
    ),
    # -- Salons (7) -----------------------------------------------------
    _t(
        "salon_price_list", "salon", "Price list",
        "Services: Haircut ₹{haircut_price}, Facial ₹{facial_price}, "
        "Colour ₹{colour_price} se. Poori list bhej dun?",
    ),
    _t(
        "salon_booking", "salon", "Booking",
        "Booking ke liye service + time bataiye. Aaj {times} free hain.",
    ),
    _t(
        "salon_bridal_enquiry", "salon", "Bridal enquiry",
        "Bridal package ₹{price} se start hai, trial included. "
        "Wedding date bataiye, availability check kar deti hoon.",
    ),
    _t(
        "salon_confirm", "salon", "Confirm",
        "Confirm ✅ {name} ji, {date} {time} {service} book hai. "
        "Late ho to pehle bata dijiyega.",
    ),
    _t(
        "salon_offer", "salon", "Offer",
        "{day} ko {service} par {discount_percent}% off. "
        "Slot limited hain, 'BOOK' likhiye.",
    ),
    _t(
        "salon_aftercare", "salon", "Aftercare",
        "{treatment} ke baad 24 ghante {care_tip} dhyan rakhiyega. "
        "Doubt ho to message kijiye.",
    ),
    _t(
        "salon_rebook", "salon", "Rebook",
        "Last visit ko {weeks} hafte ho gaye. "
        "Same service repeat kar dun is weekend?",
    ),
    # -- Coaching (6) ---------------------------------------------------
    _t(
        "coaching_admission_enquiry", "coaching", "Admission enquiry",
        "Namaste, {class_or_course} admission open hai. "
        "Fees ₹{fees}/month, demo class free hai. "
        "Class bataiye, details bhejta hoon.",
    ),
    _t(
        "coaching_demo_class", "coaching", "Demo class",
        "Free demo {date} {time} par hai. Naam + class bhejiye, "
        "seat book kar deta hoon.",
    ),
    _t(
        "coaching_fees_reminder", "coaching", "Fees reminder",
        "Gentle reminder: {month} fees ₹{fees} due hai {date} tak. "
        "UPI: {upi_id}. Receipt yahi mil jayegi.",
    ),
    _t(
        "coaching_batch_timing", "coaching", "Batch timing",
        "Batches: Subah {morning_time}, Shaam {evening_time}. "
        "Kaunsa batch suit karega?",
    ),
    _t(
        "coaching_result", "coaching", "Result",
        "Badhai ho 🎉 {student} ne {exam} mein {score} score kiya. "
        "Admission ke liye 'ADMISSION' likhiye.",
    ),
    _t(
        "coaching_parent_update", "coaching", "Parent update",
        "{student} ka is hafte ka test score {score}/{total_score} raha. "
        "Improvement areas: {topics}. Detail call par bata dun?",
    ),
)

#: Registry of all templates, keyed by template id, in pack order.
TEMPLATES: dict[str, Template] = {t.id: t for t in _TEMPLATE_LIST}


def list_templates(category: str | None = None) -> list[Template]:
    """Return templates, optionally filtered to one ``category``.

    ``category`` is one of :data:`CATEGORIES` (case-insensitive).
    Raises :class:`ValueError` for an unknown category so typos do not
    silently return an empty list.
    """
    if category is None:
        return list(_TEMPLATE_LIST)
    normalised = str(category).strip().lower()
    if normalised not in CATEGORIES:
        raise ValueError(
            f"Unknown category {category!r}. "
            f"Valid categories: {', '.join(CATEGORIES)}."
        )
    return [t for t in _TEMPLATE_LIST if t.category == normalised]


def get_template(template_id: str) -> Template:
    """Return the template with ``template_id``.

    Full ids look like ``"universal_greeting"``. An unambiguous short
    name (``"greeting"``) also works; an ambiguous one (``"confirm"``
    exists for both clinic and salon) raises :class:`KeyError` naming
    the candidates, as does an unknown id.
    """
    if template_id in TEMPLATES:
        return TEMPLATES[template_id]
    matches = [
        t for t in _TEMPLATE_LIST if t.id.split("_", 1)[1] == template_id
    ]
    if len(matches) == 1:
        return matches[0]
    if matches:
        raise KeyError(
            f"Ambiguous template id {template_id!r}; "
            f"use one of: {', '.join(t.id for t in matches)}."
        )
    raise KeyError(
        f"Unknown template id {template_id!r}. "
        f"Valid ids: {', '.join(TEMPLATES)}."
    )


def render(template: str | Template, **values: object) -> str:
    """Fill a template's ``{placeholders}`` with ``values``.

    ``template`` may be a template id (see :data:`TEMPLATES`) or a
    :class:`Template` object. Extra values are ignored. If any
    placeholder has no value, raises :class:`ValueError` naming every
    missing placeholder -- a half-filled message should never reach a
    customer.
    """
    tpl = get_template(template) if isinstance(template, str) else template
    if not isinstance(tpl, Template):
        raise TypeError(
            f"template must be a template id or Template, got {type(tpl).__name__}."
        )
    missing = [name for name in tpl.placeholders if name not in values]
    if missing:
        raise ValueError(
            f"Template {tpl.id!r} is missing value(s) for placeholder(s): "
            + ", ".join("{" + name + "}" for name in missing)
            + "."
        )
    return tpl.body.format(**values)


def normalise_indian_phone(phone: str | int) -> str:
    """Normalise an Indian mobile number to ``91XXXXXXXXXX`` digits.

    Accepts common ways people write numbers, e.g. ``"98765 43210"``,
    ``"+91-98765-43210"``, ``"09876543210"`` and ``"919876543210"``.
    The 10-digit subscriber number must start with 6-9, as Indian
    mobile numbers do. Raises :class:`ValueError` for anything else
    (landlines, foreign numbers, wrong length, letters).
    """
    if phone is None:
        raise ValueError("Phone number is empty.")
    text = str(phone).strip()
    if not text:
        raise ValueError("Phone number is empty.")
    if re.search(r"[A-Za-z]", text):
        raise ValueError(f"Phone number {phone!r} contains letters.")
    digits = re.sub(r"\D", "", text)
    if digits.startswith("0091"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        digits = "91" + digits
    if len(digits) != 12 or not digits.startswith("91"):
        raise ValueError(
            f"Phone number {phone!r} is not a valid Indian mobile number."
        )
    subscriber = digits[2:]
    if subscriber[0] not in "6789":
        raise ValueError(
            f"Phone number {phone!r} is not a valid Indian mobile number "
            "(mobile numbers start with 6-9)."
        )
    return digits


#: US-spelling alias for :func:`normalise_indian_phone`.
normalize_indian_phone = normalise_indian_phone


def wa_link(phone: str | int, message: str = "") -> str:
    """Build a ``https://wa.me/...`` click-to-chat link.

    ``phone`` is normalised with :func:`normalise_indian_phone`. If
    ``message`` is given it is URL-encoded into the ``?text=`` query so
    WhatsApp opens with the message pre-filled (the sender still taps
    send -- this is a link, not bulk automation).
    """
    number = normalise_indian_phone(phone)
    link = f"https://wa.me/{number}"
    if message:
        link += "?text=" + quote(str(message), safe="")
    return link


def build_whatsapp_link(phone: str | int, message: str = "") -> str:
    """Alias for :func:`wa_link`.

    Kept under this name as well because other FlowKaro modules use it;
    the integrator may reconcile the two into one canonical helper.
    """
    return wa_link(phone, message)
