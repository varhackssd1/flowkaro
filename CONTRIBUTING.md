# Contributing to FlowKaro

Dhanyavaad! FlowKaro exists so a small shop owner in Indirapuram, Indore or
anywhere in India can stop doing manual kaam. Contributions that help that
person are welcome.

## Ground rules

- **Synthetic data only.** Never commit real customer names, phone numbers,
  GSTINs or invoices. Use fictional examples (`09ABCDE1234F1ZY` style).
- **Stdlib-first.** Core modules must work offline with zero dependencies.
  Optional features (Excel, QR) go behind lazy imports + extras.
- **Official channels only.** WhatsApp features must use official WhatsApp
  Business features (greeting/away, quick replies, wa.me links). No bulk
  messaging, no unofficial bots — ban risk for the shop owner.
- **Not tax advice.** GST helpers calculate and format; they do not file
  returns or replace a CA. Keep disclaimers intact.
- **Hinglish welcome.** Templates and messages can mix Hindi (Roman) and
  English the way shop owners actually talk. Keep them polite, never
  threatening — especially payment reminders.

## Dev setup

```bash
git clone https://github.com/YOUR_GITHUB_USERNAME/flowkaro
cd flowkaro
python -m venv .venv && source .venv/bin/activate
pip install -e ".[excel,dev]"
python -m unittest discover -s tests -v
flowkaro demo
```

## Pull requests

1. One feature/fix per PR, with tests.
2. `python -m unittest discover -s tests` green.
3. Update README/CHANGELOG if behaviour changes.

## Good first issues

- More WhatsApp template categories (kirana, pharmacy, tuition, repair shop)
- Regional-language template packs (Hindi Devanagari, Tamil, Telugu, Marathi…)
- HSN code lookup table for common shop items
- PDF invoice rendering from the HTML invoice
