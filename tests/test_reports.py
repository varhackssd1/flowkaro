"""Tests for flowkaro.reports — synthetic data only."""

import tempfile
import unittest
from datetime import date
from pathlib import Path

from flowkaro.reports import (
    SaleRecord,
    _format_inr_local,
    alerts,
    format_inr,
    parse_date,
    parse_number,
    parse_sales_csv,
    pending_payments,
    read_sales,
    render_summary_text,
    summarise,
    write_report_xlsx,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"

try:
    import openpyxl  # noqa: F401

    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False


class TestScalarParsing(unittest.TestCase):
    def test_format_inr_indian_grouping(self):
        self.assertEqual(_format_inr_local(1000), "₹1,000")
        self.assertEqual(_format_inr_local(123456.5), "₹1,23,456.50")
        self.assertEqual(_format_inr_local(10000000), "₹1,00,00,000")
        self.assertEqual(_format_inr_local(999), "₹999")
        self.assertEqual(_format_inr_local(0), "₹0")
        self.assertEqual(_format_inr_local(-2500), "-₹2,500")
        self.assertEqual(_format_inr_local(99.999), "₹100")

    def test_format_inr_public(self):
        # May come from flowkaro.gst; either way grouping must be Indian.
        self.assertIn("1,23,456", format_inr(123456))

    def test_parse_number_tolerant(self):
        self.assertEqual(parse_number("₹1,250.50"), 1250.50)
        self.assertEqual(parse_number("Rs. 900"), 900.0)
        self.assertEqual(parse_number("  1,00,000 "), 100000.0)
        self.assertEqual(parse_number("10 pcs"), 10.0)
        self.assertEqual(parse_number("(500)"), -500.0)
        self.assertEqual(parse_number(42), 42.0)
        self.assertIsNone(parse_number(""))
        self.assertIsNone(parse_number("n/a"))
        self.assertIsNone(parse_number(None))

    def test_parse_date_formats(self):
        expected = date(2026, 12, 5)
        for text in ("05-12-2026", "2026-12-05", "05/12/2026", "05.12.2026",
                     "05-Dec-2026", " 05-12-2026 "):
            self.assertEqual(parse_date(text), expected, text)
        self.assertIsNone(parse_date("32-13-2026"))
        self.assertIsNone(parse_date(""))
        self.assertIsNone(parse_date("not a date"))


class TestParseSalesCsv(unittest.TestCase):
    def test_messy_headers_and_values(self):
        text = (
            " Date ,CUSTOMER,Product,Qty,Rate,Amount Paid\n"
            '05-12-2026,  Sharma   Store ,Rice,2,"₹1,250","₹2,000"\n'
        )
        records, errors = parse_sales_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(len(records), 1)
        record = records[0]
        self.assertEqual(record.customer, "Sharma Store")
        self.assertEqual(record.date, date(2026, 12, 5))
        self.assertEqual(record.line_total, 2500.0)
        self.assertEqual(record.balance_due, 500.0)
        self.assertEqual(record.status, "Pending")

    def test_alias_headers(self):
        text = (
            "bill_date,party,item,quantity,price,received\n"
            "2026-12-05,Demo Co,Soap,10,32,320\n"
        )
        records, _ = parse_sales_csv(text)
        self.assertEqual(records[0].status, "Paid")
        self.assertEqual(records[0].line_total, 320.0)

    def test_missing_column_raises(self):
        with self.assertRaises(ValueError) as ctx:
            parse_sales_csv("date,customer,product\n05-12-2026,A,B\n")
        self.assertIn("qty", str(ctx.exception))

    def test_empty_csv_raises(self):
        with self.assertRaises(ValueError):
            parse_sales_csv("")

    def test_bad_rows_reported_not_silent(self):
        text = (
            "date,customer,product,qty,rate,amount_paid\n"
            "05-12-2026,Good Co,Rice,1,100,100\n"
            "06-12-2026,,Rice,1,100,100\n"
            "07-12-2026,Bad Qty,Rice,many,100,100\n"
            "\n"
            "32-13-2026,Bad Date,Rice,1,100,50\n"
        )
        records, errors = parse_sales_csv(text)
        self.assertEqual([r.customer for r in records], ["Good Co", "Bad Date"])
        self.assertEqual(len(errors), 3)
        self.assertTrue(any("Line 3" in e and "customer" in e for e in errors))
        self.assertTrue(any("Line 4" in e and "qty" in e for e in errors))
        self.assertTrue(any("Line 6" in e and "date" in e for e in errors))
        self.assertIsNone(records[1].date)  # kept, not dropped

    def test_missing_amount_paid_means_unpaid(self):
        text = (
            "date,customer,product,qty,rate,amount_paid\n"
            "05-12-2026,Demo Co,Rice,2,100,\n"
        )
        records, _ = parse_sales_csv(text)
        self.assertEqual(records[0].amount_paid, 0.0)
        self.assertEqual(records[0].balance_due, 200.0)

    def test_overpayment_is_paid(self):
        record = SaleRecord("A", "Rice", 1, 100, 150)
        self.assertEqual(record.balance_due, -50.0)
        self.assertEqual(record.status, "Paid")


class TestExampleFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records, cls.errors = read_sales(EXAMPLES / "sales_sample.csv")
        cls.summary = summarise(cls.records)

    def test_all_rows_kept_one_bad_date(self):
        self.assertEqual(len(self.records), 25)
        self.assertEqual(len(self.errors), 1)
        self.assertIn("32-13-2026", self.errors[0])

    def test_summary_numbers(self):
        s = self.summary
        self.assertEqual(s["total_orders"], 25)
        self.assertEqual(s["total_sales"], 145200.0)
        self.assertEqual(s["collected"], 130780.0)
        self.assertEqual(s["pending_amount"], 14420.0)
        self.assertEqual(s["pending_orders"], 6)
        self.assertEqual(s["duplicates_flagged"], 2)
        self.assertEqual(s["top_product"], "Rice 25kg")
        self.assertEqual(s["top_customer"], "Sharma General Store")

    def test_by_product_sorted_and_consistent(self):
        by_product = self.summary["by_product"]
        self.assertEqual(by_product[0]["product"], "Rice 25kg")
        self.assertEqual(by_product[0]["sales"], 51250.0)
        self.assertAlmostEqual(
            sum(row["sales"] for row in by_product), self.summary["total_sales"]
        )
        sales = [row["sales"] for row in by_product]
        self.assertEqual(sales, sorted(sales, reverse=True))

    def test_duplicate_pair_flagged_not_dropped(self):
        dupes = [r for r in self.records if r.duplicate]
        self.assertEqual(len(dupes), 2)
        self.assertTrue(all(r.product == "Tea Powder 500g" for r in dupes))
        self.assertEqual({r.date for r in dupes}, {date(2026, 12, 11)})

    def test_pending_sorted_by_balance_desc(self):
        pending = pending_payments(self.records)
        self.assertEqual(
            [r.balance_due for r in pending],
            [5000.0, 4000.0, 1900.0, 1400.0, 1320.0, 800.0],
        )
        self.assertEqual(pending[0].customer, "Verma Traders")

    def test_alerts_cover_duplicates_and_bad_date(self):
        found = alerts(self.records)
        self.assertEqual(
            sorted(a["kind"] for a in found), ["BAD_DATE", "DUPLICATE", "DUPLICATE"]
        )

    def test_render_summary_text(self):
        text = render_summary_text(self.summary)
        self.assertIn("FlowKaro Sales Report", text)
        self.assertIn("1,45,200", text)
        self.assertIn("14,420", text)
        self.assertIn("Rice 25kg", text)


class TestSummariseEdgeCases(unittest.TestCase):
    def test_empty_records(self):
        summary = summarise([])
        self.assertEqual(summary["total_orders"], 0)
        self.assertEqual(summary["total_sales"], 0)
        self.assertIsNone(summary["top_product"])
        self.assertIsNone(summary["top_customer"])
        self.assertEqual(summary["by_product"], [])
        self.assertIn("Total orders", render_summary_text(summary))

    def test_case_insensitive_grouping(self):
        records = [
            SaleRecord("Sharma Store", "Rice", 1, 100, 100, date(2026, 12, 1)),
            SaleRecord("sharma store", "rice", 1, 300, 300, date(2026, 12, 2)),
        ]
        summary = summarise(records)
        self.assertEqual(len(summary["by_product"]), 1)
        self.assertEqual(summary["by_product"][0]["sales"], 400.0)
        self.assertEqual(summary["top_customer"], "Sharma Store")

    def test_duplicates_need_all_key_fields(self):
        base = SaleRecord("A", "Rice", 1, 100, 100, date(2026, 12, 1))
        different_rate = SaleRecord("A", "Rice", 1, 101, 101, date(2026, 12, 1))
        summary = summarise([base, different_rate])
        self.assertEqual(summary["duplicates_flagged"], 0)


@unittest.skipUnless(HAS_OPENPYXL, "openpyxl not installed")
class TestXlsx(unittest.TestCase):
    def test_write_report_workbook(self):
        records, _ = read_sales(EXAMPLES / "sales_sample.csv")
        with tempfile.TemporaryDirectory() as tmp:
            out = write_report_xlsx(records, Path(tmp) / "report.xlsx")
            workbook = openpyxl.load_workbook(out)
            self.assertEqual(
                workbook.sheetnames,
                ["Summary", "By_Product", "Clean_Data", "Pending_Payments", "Alerts"],
            )
            clean = workbook["Clean_Data"]
            self.assertEqual(clean.max_row, 26)  # header + 25, duplicates kept
            self.assertEqual(clean.freeze_panes, "A2")
            self.assertIsNotNone(clean.auto_filter.ref)
            header_fill = clean["A1"].fill
            self.assertIn("0E7C6B", str(header_fill.fgColor.rgb))
            self.assertEqual(workbook["Pending_Payments"].max_row, 7)
            self.assertEqual(workbook["Alerts"].max_row, 4)
            workbook.close()

    def test_xlsx_input_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "sales.xlsx"
            workbook = openpyxl.Workbook()
            sheet = workbook.active
            sheet.append(["Date", "Customer", "Product", "Qty", "Rate", "Amount_Paid"])
            sheet.append([date(2026, 12, 5), "Demo Co", "Rice", 2, 1250, 2000])
            sheet.append(["06/12/2026", "Demo Co", "Soap", 10, "₹32", 320])
            workbook.save(source)
            records, errors = read_sales(source)
            self.assertEqual(errors, [])
            self.assertEqual(len(records), 2)
            self.assertEqual(records[0].date, date(2026, 12, 5))
            self.assertEqual(records[0].balance_due, 500.0)
            self.assertEqual(records[1].line_total, 320.0)

    def test_unsupported_extension(self):
        with self.assertRaises(ValueError):
            read_sales("sales.txt")


if __name__ == "__main__":
    unittest.main()
