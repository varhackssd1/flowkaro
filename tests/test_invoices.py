"""Tests for flowkaro.invoices — synthetic data, fictional GSTINs only."""

import csv
import io
import tempfile
import unittest
from datetime import date
from pathlib import Path

from flowkaro.invoices import (
    DUPLICATE,
    INVALID_GSTIN_FORMAT,
    MISSING_FIELDS,
    MISSING_GSTIN,
    TOTAL_MISMATCH,
    extract_invoice,
    process_invoices,
    register_csv,
    write_register_xlsx,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "invoices"

try:
    import openpyxl  # noqa: F401

    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False

CLEAN = """TAX INVOICE (DEMO DATA - FICTIONAL)
Vendor: Demo Packaging Co
Invoice No: INV-101
Date: 05-12-2026
GSTIN: 09DEMOA0000A1Z5
Subtotal: Rs 10,000.00
GST (18%): Rs 1,800.00
Total: Rs 11,800.00
"""


class TestExtractInvoice(unittest.TestCase):
    def test_clean_invoice(self):
        record = extract_invoice(CLEAN, source="a.txt")
        self.assertEqual(record.source, "a.txt")
        self.assertEqual(record.vendor, "Demo Packaging Co")
        self.assertEqual(record.invoice_no, "INV-101")
        self.assertEqual(record.date, date(2026, 12, 5))
        self.assertEqual(record.gstin, "09DEMOA0000A1Z5")
        self.assertEqual(record.subtotal, 10000.0)
        self.assertEqual(record.gst_amount, 1800.0)
        self.assertEqual(record.gst_rate, 18.0)
        self.assertEqual(record.total, 11800.0)
        self.assertEqual(record.expected_total, 11800.0)
        self.assertEqual(record.flags, [])
        self.assertTrue(record.is_clean)

    def test_label_variants_and_rupee(self):
        text = """Fictional Foods Ltd
Invoice #: FF-2048
Invoice Date: 2026-12-15
GSTIN: 27DEMOC0000C3Z7
Taxable Value: ₹25,000.00
IGST @ 18%: ₹4,500.00
Grand Total: ₹29,500.00
"""
        record = extract_invoice(text)
        self.assertEqual(record.vendor, "Fictional Foods Ltd")  # first-line fallback
        self.assertEqual(record.invoice_no, "FF-2048")
        self.assertEqual(record.date, date(2026, 12, 15))
        self.assertEqual(record.subtotal, 25000.0)
        self.assertEqual(record.igst_amount, 4500.0)
        self.assertEqual(record.gst_amount, 4500.0)
        self.assertEqual(record.gst_rate, 18.0)
        self.assertEqual(record.total, 29500.0)
        self.assertEqual(record.flags, [])

    def test_bill_no_and_slash_date(self):
        text = CLEAN.replace("Invoice No: INV-101", "Bill No: MT-2026/105").replace(
            "05-12-2026", "05/12/2026"
        )
        record = extract_invoice(text)
        self.assertEqual(record.invoice_no, "MT-2026/105")
        self.assertEqual(record.date, date(2026, 12, 5))

    def test_cgst_sgst_combined(self):
        text = CLEAN.replace(
            "GST (18%): Rs 1,800.00", "CGST (9%): Rs 900.00\nSGST (9%): Rs 900.00"
        )
        record = extract_invoice(text)
        self.assertEqual(record.cgst_amount, 900.0)
        self.assertEqual(record.sgst_amount, 900.0)
        self.assertEqual(record.gst_amount, 1800.0)
        self.assertEqual(record.gst_rate, 18.0)
        self.assertEqual(record.flags, [])

    def test_gst_rate_inferred_from_amounts(self):
        text = CLEAN.replace("GST (18%):", "GST:")
        record = extract_invoice(text)
        self.assertEqual(record.gst_amount, 1800.0)
        self.assertEqual(record.gst_rate, 18.0)

    def test_subtotal_not_mistaken_for_total(self):
        # "Subtotal" contains "total"; the grand total must win.
        record = extract_invoice(CLEAN)
        self.assertNotEqual(record.total, record.subtotal)

    def test_bare_gstin_found(self):
        text = CLEAN.replace("GSTIN: 09DEMOA0000A1Z5", "Regd. 09DEMOA0000A1Z5 (UP)")
        record = extract_invoice(text)
        self.assertEqual(record.gstin, "09DEMOA0000A1Z5")
        self.assertNotIn(MISSING_GSTIN, record.flags)


class TestValidationFlags(unittest.TestCase):
    def test_total_mismatch(self):
        record = extract_invoice(CLEAN.replace("Rs 11,800.00", "Rs 12,300.00"))
        self.assertIn(TOTAL_MISMATCH, record.flags)
        self.assertEqual(record.expected_total, 11800.0)

    def test_rounding_within_one_rupee_ok(self):
        record = extract_invoice(CLEAN.replace("Rs 11,800.00", "Rs 11,800.60"))
        self.assertNotIn(TOTAL_MISMATCH, record.flags)

    def test_missing_gstin(self):
        text = CLEAN.replace("GSTIN: 09DEMOA0000A1Z5\n", "")
        record = extract_invoice(text)
        self.assertIn(MISSING_GSTIN, record.flags)
        self.assertNotIn(INVALID_GSTIN_FORMAT, record.flags)

    def test_invalid_gstin_format(self):
        for bad in ("GSTIN: 12345", "GSTIN: NOT-A-GSTIN", "GSTIN: 09DEMO0000A1Z5"):
            record = extract_invoice(CLEAN.replace("GSTIN: 09DEMOA0000A1Z5", bad))
            self.assertIn(INVALID_GSTIN_FORMAT, record.flags, bad)

    def test_missing_fields(self):
        record = extract_invoice("Vendor: Demo Co\nTotal: Rs 100.00\n")
        self.assertIn(MISSING_FIELDS, record.flags)
        self.assertEqual(
            set(record.missing_fields), {"invoice_no", "date", "subtotal"}
        )
        self.assertIn(MISSING_GSTIN, record.flags)

    def test_empty_text(self):
        record = extract_invoice("")
        self.assertIn(MISSING_FIELDS, record.flags)
        self.assertIsNone(record.expected_total)
        self.assertFalse(record.is_clean)


class TestProcessInvoices(unittest.TestCase):
    def test_duplicate_pair_flagged(self):
        records, summary = process_invoices({"a.txt": CLEAN, "b.txt": CLEAN})
        self.assertTrue(all(DUPLICATE in r.flags for r in records))
        self.assertEqual(summary["duplicates_flagged"], 2)
        self.assertEqual(summary["clean"], 0)

    def test_same_number_different_vendor_not_duplicate(self):
        other = CLEAN.replace("Demo Packaging Co", "Other Demo Co")
        records, summary = process_invoices({"a.txt": CLEAN, "b.txt": other})
        self.assertEqual(summary["duplicates_flagged"], 0)
        self.assertEqual(summary["clean"], 2)

    def test_duplicate_check_case_insensitive(self):
        shouty = CLEAN.replace("Demo Packaging Co", "DEMO PACKAGING CO").replace(
            "INV-101", "inv-101"
        )
        _, summary = process_invoices({"a.txt": CLEAN, "b.txt": shouty})
        self.assertEqual(summary["duplicates_flagged"], 2)

    def test_summary_totals(self):
        mismatch = CLEAN.replace("INV-101", "INV-102").replace(
            "Rs 11,800.00", "Rs 12,800.00"
        )
        _, summary = process_invoices({"a.txt": CLEAN, "b.txt": mismatch})
        self.assertEqual(summary["total_invoices"], 2)
        self.assertEqual(summary["total_value"], 24600.0)
        self.assertEqual(summary["subtotal_total"], 20000.0)
        self.assertEqual(summary["gst_total"], 3600.0)
        self.assertEqual(summary["mismatches"], 1)
        self.assertEqual(summary["flagged"], 1)
        self.assertEqual(summary["clean"], 1)


class TestExampleFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        texts = {
            path.name: path.read_text(encoding="utf-8")
            for path in sorted(EXAMPLES.glob("*.txt"))
        }
        cls.records, cls.summary = process_invoices(texts)

    def test_four_invoices(self):
        self.assertEqual(self.summary["total_invoices"], 4)
        self.assertEqual(self.summary["total_value"], 63040.0)
        self.assertEqual(self.summary["subtotal_total"], 53000.0)
        self.assertEqual(self.summary["gst_total"], 9540.0)

    def test_flags(self):
        self.assertEqual(self.summary["duplicates_flagged"], 2)
        self.assertEqual(self.summary["mismatches"], 1)
        self.assertEqual(self.summary["missing_gstin"], 0)
        self.assertEqual(self.summary["clean"], 1)
        by_source = {r.source: r for r in self.records}
        mismatch = by_source["invoice_03_mismatch_traders.txt"]
        self.assertEqual(mismatch.flags, [TOTAL_MISMATCH])
        self.assertEqual(mismatch.expected_total, 9440.0)
        self.assertEqual(mismatch.total, 9940.0)
        clean = by_source["invoice_04_fictional_foods.txt"]
        self.assertEqual(clean.flags, [])
        self.assertEqual(clean.igst_amount, 4500.0)

    def test_register_csv(self):
        rows = list(csv.DictReader(io.StringIO(register_csv(self.records))))
        self.assertEqual(len(rows), 4)
        self.assertEqual(rows[0]["vendor"], "Demo Packaging Co")
        self.assertEqual(rows[0]["flags"], DUPLICATE)
        self.assertEqual(rows[2]["flags"], TOTAL_MISMATCH)
        self.assertEqual(rows[2]["expected_total"], "9440.00")
        self.assertEqual(rows[3]["flags"], "OK")
        self.assertEqual(rows[3]["date"], "2026-12-15")


@unittest.skipUnless(HAS_OPENPYXL, "openpyxl not installed")
class TestXlsxRegister(unittest.TestCase):
    def test_write_register_workbook(self):
        texts = {
            path.name: path.read_text(encoding="utf-8")
            for path in sorted(EXAMPLES.glob("*.txt"))
        }
        records, _ = process_invoices(texts)
        with tempfile.TemporaryDirectory() as tmp:
            out = write_register_xlsx(records, Path(tmp) / "register.xlsx")
            workbook = openpyxl.load_workbook(out)
            self.assertEqual(workbook.sheetnames, ["Summary", "Invoice_Register"])
            register = workbook["Invoice_Register"]
            self.assertEqual(register.max_row, 5)
            self.assertEqual(register.freeze_panes, "A2")
            self.assertIn("0E7C6B", str(register["A1"].fill.fgColor.rgb))
            # Flagged rows (2,3 duplicate; 4 mismatch) yellow, clean row 5 not.
            for row in (2, 3, 4):
                self.assertIn("FFF2CC", str(register.cell(row, 1).fill.fgColor.rgb))
            self.assertNotIn("FFF2CC", str(register.cell(5, 1).fill.fgColor.rgb))
            # Money stays numeric.
            self.assertEqual(register.cell(5, 9).value, 29500.0)
            workbook.close()


if __name__ == "__main__":
    unittest.main()
