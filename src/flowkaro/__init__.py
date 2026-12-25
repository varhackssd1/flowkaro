"""FlowKaro — open-source automation toolkit for Indian small businesses.

Manual kaam band. System on.

Modules:
    gst        GSTIN validation, CGST/SGST/IGST calculation, HTML invoices,
               Indian amount-in-words and ₹ formatting.
    upi        UPI payment links and WhatsApp (wa.me) link building.
    whatsapp   30 ready Hinglish WhatsApp Business templates (official
               features only — no bulk/spam automation).
    reminders  Polite Hinglish payment-reminder planning by due bucket.
    leads      Lead capture parsing and a simple lead tracker.
    reports    Messy sales CSV/Excel -> clean summary, pending, alerts.
    invoices   Invoice text -> register with mismatch/duplicate flags.

Everything is stdlib-first and works offline. Excel output uses openpyxl
when installed (``pip install flowkaro[excel]``).

Not tax advice and not GST filing software.
"""

__version__ = "0.1.0"

__all__ = ["__version__"]
