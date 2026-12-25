"""FlowKaro command-line interface.

Examples:
    flowkaro demo
    flowkaro invoice --seller "Sharma Traders" --seller-state 09 \
        --buyer " Gupta Stores" --buyer-state 09 \
        --item "Rice 25kg:10:1450:5" --item "Delivery:1:500:18" \
        --out invoice.html
    flowkaro upi --vpa sharmatraders@okhdfcbank --name "Sharma Traders" \
        --amount 15225 --note "Invoice INV-101"
    flowkaro whatsapp list --category clinic
    flowkaro whatsapp render greeting --set business="Sharma Traders"
    flowkaro report examples/sales_sample.csv
    flowkaro invoices examples/invoices/
    flowkaro reminders dues.csv --business "Sharma Traders" --upi sharmatraders@okhdfcbank
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from . import __version__


def _cmd_demo(_args) -> int:
    from .gst import format_inr
    from .reminders import DuePayment, plan_reminders
    from .upi import build_upi_link, build_whatsapp_link
    from .whatsapp import render

    print("FlowKaro demo — synthetic data, sab offline chalta hai\n")
    print("1) WhatsApp greeting template:")
    print("   " + render("greeting", business="Sharma Traders"))
    link = build_upi_link(
        "sharmatraders@okhdfcbank", "Sharma Traders",
        amount=Decimal("15225"), note="Invoice INV-101",
    )
    print(f"\n2) UPI payment link for {format_inr(Decimal('15225'))}:\n   {link}")
    print("\n3) WhatsApp link with prefilled message:")
    print("   " + build_whatsapp_link(
        "98765 43210", "Namaste, mujhe price details chahiye"))
    dues = [
        DuePayment("Gupta Stores", "9876543210", Decimal("15225"),
                   date.today(), invoice_no="INV-101"),
    ]
    print("\n4) Payment reminder (due today):")
    for _due, _bucket, message in plan_reminders(dues, date.today()):
        print("   " + message.replace("\n", "\n   "))
    print("\nTry: flowkaro report examples/sales_sample.csv")
    return 0


def _parse_item(spec: str) -> dict:
    parts = spec.rsplit(":", 3)
    if len(parts) != 4:
        raise argparse.ArgumentTypeError(
            f"item must be 'Description:qty:rate:gst_rate', got {spec!r}")
    desc, qty, rate, gst = parts
    return {"description": desc.strip(), "qty": Decimal(qty),
            "rate": Decimal(rate), "gst_rate": Decimal(gst)}


def _cmd_invoice(args) -> int:
    from .gst import Invoice, LineItem, render_invoice_html

    items = [LineItem(**it) for it in args.item]
    invoice = Invoice(
        invoice_number=args.invoice_no,
        seller_name=args.seller, seller_gstin=args.seller_gstin,
        seller_state=args.seller_state,
        buyer_name=args.buyer, buyer_gstin=args.buyer_gstin or None,
        buyer_state=args.buyer_state,
        invoice_date=args.date or date.today().isoformat(),
        items=items,
    )
    calc = invoice.calculate()
    html = render_invoice_html(invoice)
    if args.out:
        Path(args.out).write_text(html, encoding="utf-8")
        print(f"Wrote {args.out}  total={calc.grand_total}")
    else:
        print(html)
    return 0


def _cmd_upi(args) -> int:
    from .upi import build_upi_link

    print(build_upi_link(
        args.vpa, args.name,
        amount=Decimal(args.amount) if args.amount else None,
        note=args.note, txn_ref=args.ref))
    return 0


def _cmd_whatsapp(args) -> int:
    from .whatsapp import list_templates, render

    if args.action == "list":
        for t in list_templates(category=args.category):
            print(f"{t.id:24s} [{t.category}] {t.title}")
        return 0
    values = {}
    for pair in args.set or []:
        if "=" not in pair:
            print(f"--set needs key=value, got {pair!r}", file=sys.stderr)
            return 2
        k, v = pair.split("=", 1)
        values[k.strip()] = v
    print(render(args.template, **values))
    return 0


def _cmd_report(args) -> int:
    from .reports import (parse_sales_csv, render_summary_text, summarise,
                          write_report_xlsx)

    text = Path(args.csv).read_text(encoding="utf-8-sig")
    records, errors = parse_sales_csv(text)
    print(render_summary_text(summarise(records)))
    if errors:
        print(f"\n{len(errors)} row(s) skipped/flagged:")
        for e in errors[:10]:
            print(f"  - {e}")
    if args.xlsx:
        write_report_xlsx(records, args.xlsx)
        print(f"\nWrote {args.xlsx}")
    return 0


def _cmd_invoices(args) -> int:
    from .invoices import process_invoices, register_csv, write_register_xlsx

    folder = Path(args.folder)
    texts = {p.name: p.read_text(encoding="utf-8", errors="replace")
             for p in sorted(folder.glob("*.txt"))}
    if not texts:
        print(f"No .txt invoices in {folder}", file=sys.stderr)
        return 2
    records, summary = process_invoices(texts)
    print(f"Invoices: {summary['total_invoices']}  "
          f"total: {summary['total_value']}  "
          f"mismatches: {summary['mismatches']}  "
          f"duplicates: {summary['duplicates_flagged']}")
    for r in records:
        flags = ", ".join(r.flags) if r.flags else "OK"
        print(f"  {r.source:20s} {r.vendor:24s} {r.invoice_no:10s} "
              f"{r.total:>12}  {flags}")
    if args.csv:
        Path(args.csv).write_text(register_csv(records), encoding="utf-8")
        print(f"Wrote {args.csv}")
    if args.xlsx:
        write_register_xlsx(records, args.xlsx)
        print(f"Wrote {args.xlsx}")
    return 0


def _cmd_reminders(args) -> int:
    from .reminders import parse_dues_csv, plan_reminders

    text = Path(args.csv).read_text(encoding="utf-8-sig")
    dues, errors = parse_dues_csv(text)
    for due, bucket, message in plan_reminders(
            dues, date.today(), business_name=args.business, upi_id=args.upi):
        print(f"[{bucket}] {due.customer} — {due.amount}")
        print("  " + message.replace("\n", "\n  "))
        print()
    if errors:
        print(f"{len(errors)} row error(s):", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="flowkaro",
        description="FlowKaro — automation toolkit for Indian small "
                    "businesses. Manual kaam band. System on.")
    p.add_argument("--version", action="version",
                   version=f"flowkaro {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("demo", help="offline demo with synthetic data"
                   ).set_defaults(func=_cmd_demo)

    inv = sub.add_parser("invoice", help="generate a GST invoice (HTML)")
    inv.add_argument("--seller", required=True)
    inv.add_argument("--seller-gstin", required=True)
    inv.add_argument("--seller-state", required=True,
                     help="2-digit GST state code, e.g. 09 for UP")
    inv.add_argument("--buyer", required=True)
    inv.add_argument("--buyer-gstin", default="")
    inv.add_argument("--buyer-state", required=True)
    inv.add_argument("--invoice-no", default="INV-001")
    inv.add_argument("--date", default=None, help="YYYY-MM-DD")
    inv.add_argument("--item", action="append", required=True,
                     type=_parse_item,
                     help="'Description:qty:rate:gst_rate' (repeatable)")
    inv.add_argument("--out", default=None, help="write HTML to this file")
    inv.set_defaults(func=_cmd_invoice)

    upi = sub.add_parser("upi", help="build a UPI payment link")
    upi.add_argument("--vpa", required=True, help="UPI id, e.g. shop@okhdfcbank")
    upi.add_argument("--name", required=True, help="payee name")
    upi.add_argument("--amount", default=None)
    upi.add_argument("--note", default=None)
    upi.add_argument("--ref", default=None, help="transaction reference")
    upi.set_defaults(func=_cmd_upi)

    wa = sub.add_parser("whatsapp", help="Hinglish WhatsApp templates")
    wa.add_argument("action", choices=["list", "render"])
    wa.add_argument("template", nargs="?", help="template id (render)")
    wa.add_argument("--category", default=None,
                    choices=["universal", "clinic", "salon", "coaching"])
    wa.add_argument("--set", action="append",
                    help="placeholder value key=value (repeatable)")
    wa.set_defaults(func=_cmd_whatsapp)

    rep = sub.add_parser("report", help="sales CSV -> summary report")
    rep.add_argument("csv")
    rep.add_argument("--xlsx", default=None, help="also write Excel report")
    rep.set_defaults(func=_cmd_report)

    invs = sub.add_parser("invoices",
                          help="invoice .txt folder -> register + flags")
    invs.add_argument("folder")
    invs.add_argument("--csv", default=None)
    invs.add_argument("--xlsx", default=None)
    invs.set_defaults(func=_cmd_invoices)

    rem = sub.add_parser("reminders", help="payment reminder plan from dues CSV")
    rem.add_argument("csv", help="customer,phone,amount,due_date[,invoice_no]")
    rem.add_argument("--business", default="your shop")
    rem.add_argument("--upi", default=None)
    rem.set_defaults(func=_cmd_reminders)

    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
