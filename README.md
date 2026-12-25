# FlowKaro 🇮🇳

**Manual kaam band. System on.**

Open-source automation toolkit for Indian small businesses — GST invoices,
UPI payment links, Hinglish WhatsApp templates, payment reminders, sales
reports and invoice registers. Offline, stdlib-first Python, zero lock-in.

[![CI](https://github.com/YOUR_GITHUB_USERNAME/flowkaro/actions/workflows/ci.yml/badge.svg)](https://github.com/YOUR_GITHUB_USERNAME/flowkaro/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-teal.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

## The problem

Tens of millions of Indian shops, clinics, salons and coaching centres run on
WhatsApp, UPI and a battered Excel sheet. Global SaaS is priced and designed
for someone else; local tools are closed and subscription-locked; and almost
nothing open-source speaks Hinglish or understands GST splits, UPI VPAs and
Indian number formatting.

FlowKaro is the missing basics, as free inspectable code a developer can
embed and a shop owner can actually use.

## 60-second quickstart

```bash
pip install flowkaro            # core: zero dependencies
pip install "flowkaro[excel]"   # + Excel report/register output

flowkaro demo                   # offline demo, synthetic data
flowkaro report examples/sales_sample.csv
flowkaro invoices examples/invoices/
flowkaro whatsapp list --category clinic
flowkaro upi --vpa sharmatraders@okhdfcbank --name "Sharma Traders" --amount 15225
```

Generate a GST invoice (CGST+SGST intra-state, IGST inter-state):

```bash
flowkaro invoice \
  --seller "Sharma Traders" --seller-state 09 --seller-gstin 09ABCDE1234F1ZY \
  --buyer "Gupta Stores" --buyer-state 09 \
  --item "Rice 25kg:10:1450:5" --item "Delivery:1:500:18" \
  --out invoice.html
```

Or as a library:

```python
from decimal import Decimal
from flowkaro.gst import validate_gstin, amount_in_words_indian, format_inr
from flowkaro.upi import build_upi_link
from flowkaro.whatsapp import render

print(format_inr(Decimal("123456.50")))          # ₹1,23,456.50
print(amount_in_words_indian(Decimal("15225")))  # Fifteen Thousand Two Hundred Twenty Five Rupees Only
print(build_upi_link("sharmatraders@okhdfcbank", "Sharma Traders",
                     amount=Decimal("15225"), note="Invoice INV-101"))
print(render("greeting", business="Sharma Traders"))
```

## Features

| Module | What it does |
|---|---|
| `gst` | GSTIN validation (format + checksum), state lookup, CGST/SGST/IGST calculation with `Decimal`, printable HTML invoices, Indian amount-in-words (lakh/crore), ₹ formatting |
| `upi` | UPI payment-link builder/parser with VPA validation, wa.me link builder with Indian phone normalisation |
| `whatsapp` | 30 ready Hinglish WhatsApp Business templates — universal / clinic / salon / coaching — with placeholder rendering. Official features only, no bulk bots |
| `reminders` | Payment-reminder planning: due buckets (upcoming → 30+ days overdue) with polite escalating Hinglish messages |
| `leads` | Parse lead details from a WhatsApp-style message, CSV lead tracker with follow-up dates |
| `reports` | Messy sales CSV/Excel → clean summary, pending payments, duplicate alerts (flagged, never dropped); optional styled Excel workbook |
| `invoices` | Invoice text → register with total-mismatch, duplicate and GSTIN flags; CSV/Excel export |

## Demo output

`flowkaro demo` (synthetic data, fully offline):

```text
FlowKaro demo — synthetic data, sab offline chalta hai

1) WhatsApp greeting template:
   Namaste 🙏 Sharma Traders mein swagat hai. Aapko kya chahiye? Price / Timing / Booking — bas likh dijiye, hum turant reply karenge.

2) UPI payment link for ₹15,225.00:
   upi://pay?pa=sharmatraders%40okhdfcbank&pn=Sharma%20Traders&am=15225.00&cu=INR&tn=Invoice%20INV-101

3) WhatsApp link with prefilled message:
   https://wa.me/919876543210?text=Namaste%2C%20mujhe%20price%20details%20chahiye

4) Payment reminder (due today):
   Namaste Gupta Stores ji,
   Gentle reminder: ₹15,225 (Invoice INV-101) ki payment aaj due hai. Jab convenient ho, bhej dijiyega.
```

`flowkaro report examples/sales_sample.csv` on the bundled synthetic data:

```text
FlowKaro Sales Report
==========================================
Total orders       : 25
Total sales        : ₹1,45,200.00
Collected          : ₹1,30,780.00
Pending            : ₹14,420.00  (6 order(s))
Duplicates flagged : 2 (kept, verify manually)
Top product        : Rice 25kg
Top customer       : Sharma General Store
```

183 tests, all passing (`python -m unittest discover -s tests`).

## Design principles

- **Offline & stdlib-first.** Core works with zero dependencies; Excel/QR
  are optional extras behind lazy imports.
- **Synthetic data only** in examples and tests. Your real hisaab stays yours.
- **Official channels only.** WhatsApp helpers target official WhatsApp
  Business features — no unofficial bulk messaging that gets numbers banned.
- **Polite by default.** Reminder messages escalate in clarity, never in
  threats. Relationships > recovery.
- **Not tax advice.** GST helpers calculate and format; filing and advice
  belong to your CA.

## Roadmap

- [ ] Regional template packs (Devanagari Hindi, Tamil, Telugu, Marathi…)
- [ ] HSN code lookup for common shop items
- [ ] PDF invoice rendering
- [ ] Kirana / pharmacy / repair-shop template categories
- [ ] Tally/Zoho CSV export formats
- [ ] Agent Worker integration: agent teams that run FlowKaro automations
      and escalate only real decisions to the owner

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Good first issues: new template
categories, regional packs, HSN data. Tests:

```bash
pip install -e ".[excel,dev]"
python -m unittest discover -s tests -v
```

## License

MIT — see [LICENSE](LICENSE). Built by Varun as the open core of FlowKaro,
an automation studio for Indian small businesses.
