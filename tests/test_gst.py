"""Tests for flowkaro.gst. All businesses/GSTINs below are synthetic."""

import unittest
from datetime import date
from decimal import Decimal

from flowkaro.gst import (
    STATE_CODES,
    Invoice,
    LineItem,
    amount_in_words_indian,
    calculate_tax,
    compute_gstin_checksum,
    extract_pan,
    extract_state_code,
    format_inr,
    parse_gstin,
    render_invoice_html,
    resolve_state_code,
    state_name_for_code,
    validate_gstin,
)

# Synthetic GSTINs whose checksum characters were computed independently
# of the implementation (mod-36, factor alternating 1,2 from the left).
VALID_GSTINS = {
    "27ABCDE1234F1Z0": ("27", "Maharashtra", "ABCDE1234F"),
    "09ABCDE1234F1ZY": ("09", "Uttar Pradesh", "ABCDE1234F"),
    "29PQRST6789K2ZR": ("29", "Karnataka", "PQRST6789K"),
    "07AAAPL1234C1ZG": ("07", "Delhi", "AAAPL1234C"),
}


def make_gstin(state="27", pan="ABCDE1234F", entity="1"):
    prefix = f"{state}{pan}{entity}Z"
    return prefix + compute_gstin_checksum(prefix)


class TestGSTINChecksum(unittest.TestCase):
    def test_known_checksum_characters(self):
        self.assertEqual(compute_gstin_checksum("27ABCDE1234F1Z"), "0")
        self.assertEqual(compute_gstin_checksum("09ABCDE1234F1Z"), "Y")
        self.assertEqual(compute_gstin_checksum("29PQRST6789K2Z"), "R")
        self.assertEqual(compute_gstin_checksum("07AAAPL1234C1Z"), "G")

    def test_constructed_gstin_validates(self):
        for state in ("01", "06", "19", "24", "33", "38"):
            with self.subTest(state=state):
                self.assertTrue(validate_gstin(make_gstin(state=state)))

    def test_checksum_rejects_wrong_length_and_chars(self):
        with self.assertRaises(ValueError):
            compute_gstin_checksum("27ABCDE1234F1")  # 13 chars
        with self.assertRaises(ValueError):
            compute_gstin_checksum("27ABCDE1234F1Z0")  # 15 chars
        with self.assertRaises(ValueError):
            compute_gstin_checksum("27ABCDE1234F!Z")


class TestValidateGSTIN(unittest.TestCase):
    def test_valid_examples(self):
        for gstin in VALID_GSTINS:
            with self.subTest(gstin=gstin):
                self.assertTrue(validate_gstin(gstin))

    def test_lowercase_and_whitespace_tolerated(self):
        self.assertTrue(validate_gstin("  27abcde1234f1z0  "))

    def test_wrong_checksum_rejected(self):
        self.assertFalse(validate_gstin("27ABCDE1234F1Z1"))
        self.assertFalse(validate_gstin("09ABCDE1234F1Z0"))

    def test_checksum_can_be_skipped_explicitly(self):
        self.assertTrue(validate_gstin("27ABCDE1234F1Z1", verify_checksum=False))

    def test_malformed_rejected(self):
        bad = [
            "",
            "27ABCDE1234F1Z",        # too short
            "27ABCDE1234F1Z00",      # too long
            "2AABCDE1234F1Z0",       # state code not numeric
            "27ABCD12345F1Z0",       # PAN shape wrong
            "27ABCDE12345F1Z0",      # PAN shape wrong
            "27ABCDE1234F1A0",       # 14th char must be Z
            "27ABCDE1234F0Z0",       # entity char cannot be 0
            "39ABCDE1234F1Z0",       # unknown state code
            "00ABCDE1234F1Z0",       # unknown state code
            "27 ABCDE1234F1Z0",      # embedded space
            None,
            27,
            ["27ABCDE1234F1Z0"],
        ]
        for value in bad:
            with self.subTest(value=value):
                self.assertFalse(validate_gstin(value))


class TestParseGSTIN(unittest.TestCase):
    def test_components(self):
        for gstin, (code, name, pan) in VALID_GSTINS.items():
            with self.subTest(gstin=gstin):
                info = parse_gstin(gstin)
                self.assertEqual(info.gstin, gstin)
                self.assertEqual(info.state_code, code)
                self.assertEqual(info.state_name, name)
                self.assertEqual(info.pan, pan)
                self.assertEqual(extract_pan(gstin), pan)
                self.assertEqual(extract_state_code(gstin), code)

    def test_parse_rejects_invalid(self):
        with self.assertRaises(ValueError):
            parse_gstin("27ABCDE1234F1Z1")  # checksum
        with self.assertRaises(ValueError):
            parse_gstin("not-a-gstin")
        with self.assertRaises(ValueError):
            extract_pan("27ABCDE1234F1Z1")


class TestStateCodes(unittest.TestCase):
    def test_all_codes_01_to_38_present(self):
        for number in range(1, 39):
            code = f"{number:02d}"
            with self.subTest(code=code):
                self.assertIn(code, STATE_CODES)
                self.assertTrue(STATE_CODES[code])

    def test_lookup_by_code(self):
        self.assertEqual(state_name_for_code("27"), "Maharashtra")
        self.assertEqual(state_name_for_code(9), "Uttar Pradesh")
        self.assertEqual(state_name_for_code("07"), "Delhi")
        with self.assertRaises(ValueError):
            state_name_for_code("39")
        with self.assertRaises(ValueError):
            state_name_for_code("XX")

    def test_resolve_code_or_name(self):
        self.assertEqual(resolve_state_code("27"), "27")
        self.assertEqual(resolve_state_code(27), "27")
        self.assertEqual(resolve_state_code("Maharashtra"), "27")
        self.assertEqual(resolve_state_code("  uttar   pradesh "), "09")
        self.assertEqual(resolve_state_code("Karnataka"), "29")
        with self.assertRaises(ValueError):
            resolve_state_code("Atlantis")
        with self.assertRaises(ValueError):
            resolve_state_code(99 - 60)  # 39, unknown


class TestCalculateTax(unittest.TestCase):
    def test_intra_state_splits_cgst_sgst(self):
        result = calculate_tax(
            [LineItem("Consulting", qty=2, rate=1000, gst_rate=18, hsn="9983")],
            seller_state="27",
            buyer_state="Maharashtra",
        )
        self.assertTrue(result.is_intra_state)
        self.assertEqual(result.taxable_total, Decimal("2000.00"))
        self.assertEqual(result.cgst_total, Decimal("180.00"))
        self.assertEqual(result.sgst_total, Decimal("180.00"))
        self.assertEqual(result.igst_total, Decimal("0.00"))
        self.assertEqual(result.total_tax, Decimal("360.00"))
        self.assertEqual(result.grand_total, Decimal("2360.00"))
        self.assertEqual(result.lines[0].line_total, Decimal("2360.00"))

    def test_inter_state_charges_igst(self):
        result = calculate_tax(
            [LineItem("Consulting", qty=2, rate=1000, gst_rate=18)],
            seller_state="Maharashtra",
            buyer_state="09",
        )
        self.assertFalse(result.is_intra_state)
        self.assertEqual(result.cgst_total, Decimal("0.00"))
        self.assertEqual(result.sgst_total, Decimal("0.00"))
        self.assertEqual(result.igst_total, Decimal("360.00"))
        self.assertEqual(result.grand_total, Decimal("2360.00"))

    def test_mixed_rates_and_dict_items(self):
        result = calculate_tax(
            [
                {"description": "Widget", "qty": 3, "rate": "499.50",
                 "gst_rate": 12, "hsn": "8471"},
                {"description": "Support", "qty": 1, "rate": 1000,
                 "gst_rate": 18},
                {"description": "Exempt item", "qty": 1, "rate": 250,
                 "gst_rate": 0},
            ],
            seller_state="29",
            buyer_state="29",
        )
        # 1498.50 @12% = 179.82 ; 1000 @18% = 180.00 ; 250 @0% = 0
        self.assertEqual(result.taxable_total, Decimal("2748.50"))
        self.assertEqual(result.total_tax, Decimal("359.82"))
        self.assertEqual(result.cgst_total + result.sgst_total,
                         result.total_tax)
        self.assertEqual(result.grand_total, Decimal("3108.32"))
        self.assertEqual(len(result.lines), 3)

    def test_paise_rounding_and_odd_split(self):
        # Taxable 10.05 @ 5% = 0.5025 -> 0.50 tax, split 0.25/0.25.
        result = calculate_tax(
            [LineItem("Odd", qty=1, rate="10.05", gst_rate=5)],
            "07", "07",
        )
        self.assertEqual(result.total_tax, Decimal("0.50"))
        self.assertEqual(result.cgst_total, Decimal("0.25"))
        self.assertEqual(result.sgst_total, Decimal("0.25"))
        # Tax of one paisa: CGST takes the rounded half, SGST the rest,
        # and the two always sum back to the line tax.
        result = calculate_tax(
            [LineItem("Tiny", qty=1, rate="0.20", gst_rate=5)],
            "07", "07",
        )
        self.assertEqual(result.total_tax, Decimal("0.01"))
        self.assertEqual(result.cgst_total + result.sgst_total,
                         Decimal("0.01"))

    def test_fractional_quantity(self):
        result = calculate_tax(
            [LineItem("Fabric (metres)", qty="2.5", rate=400, gst_rate=5)],
            "24", "27",
        )
        self.assertEqual(result.taxable_total, Decimal("1000.00"))
        self.assertEqual(result.igst_total, Decimal("50.00"))

    def test_invalid_inputs(self):
        item = LineItem("X", qty=1, rate=100, gst_rate=18)
        with self.assertRaises(ValueError):
            calculate_tax([], "27", "27")
        with self.assertRaises(ValueError):
            calculate_tax([item], "Nowhere", "27")
        with self.assertRaises(ValueError):
            LineItem("", qty=1, rate=100, gst_rate=18)
        with self.assertRaises(ValueError):
            LineItem("X", qty=0, rate=100, gst_rate=18)
        with self.assertRaises(ValueError):
            LineItem("X", qty=1, rate=-5, gst_rate=18)
        with self.assertRaises(ValueError):
            LineItem("X", qty=1, rate=100, gst_rate=101)
        with self.assertRaises(ValueError):
            calculate_tax([{"qty": 1}], "27", "27")


class TestAmountInWords(unittest.TestCase):
    def test_spec_example(self):
        self.assertEqual(
            amount_in_words_indian("123456.50"),
            "One Lakh Twenty Three Thousand Four Hundred Fifty Six "
            "Rupees and Fifty Paise Only",
        )

    def test_zero_and_paise_only(self):
        self.assertEqual(amount_in_words_indian(0), "Zero Rupees Only")
        self.assertEqual(amount_in_words_indian("0.00"), "Zero Rupees Only")
        self.assertEqual(amount_in_words_indian("0.50"), "Fifty Paise Only")
        self.assertEqual(amount_in_words_indian("0.01"), "One Paisa Only")

    def test_singular_rupee(self):
        self.assertEqual(amount_in_words_indian(1), "One Rupee Only")
        self.assertEqual(
            amount_in_words_indian("1.01"), "One Rupee and One Paisa Only"
        )

    def test_indian_scales(self):
        cases = {
            100: "One Hundred Rupees Only",
            999: "Nine Hundred Ninety Nine Rupees Only",
            1000: "One Thousand Rupees Only",
            100000: "One Lakh Rupees Only",
            1000000: "Ten Lakh Rupees Only",
            10000000: "One Crore Rupees Only",
            12345678: (
                "One Crore Twenty Three Lakh Forty Five Thousand "
                "Six Hundred Seventy Eight Rupees Only"
            ),
            100000000: "Ten Crore Rupees Only",
            1000000000: "One Hundred Crore Rupees Only",
        }
        for amount, expected in cases.items():
            with self.subTest(amount=amount):
                self.assertEqual(amount_in_words_indian(amount), expected)

    def test_rounding_to_paise(self):
        self.assertEqual(
            amount_in_words_indian("10.005"),
            "Ten Rupees and One Paisa Only",
        )
        self.assertEqual(amount_in_words_indian("10.004"), "Ten Rupees Only")

    def test_negative_rejected(self):
        with self.assertRaises(ValueError):
            amount_in_words_indian(-1)


class TestFormatINR(unittest.TestCase):
    def test_indian_grouping(self):
        cases = {
            0: "₹0.00",
            5: "₹5.00",
            999: "₹999.00",
            1000: "₹1,000.00",
            10000: "₹10,000.00",
            100000: "₹1,00,000.00",
            "123456.50": "₹1,23,456.50",
            10000000: "₹1,00,00,000.00",
            "123456789.10": "₹12,34,56,789.10",
        }
        for amount, expected in cases.items():
            with self.subTest(amount=amount):
                self.assertEqual(format_inr(amount), expected)

    def test_without_symbol_and_negative(self):
        self.assertEqual(format_inr("1234.5", symbol=False), "1,234.50")
        self.assertEqual(format_inr(-1234), "-₹1,234.00")

    def test_rounding(self):
        self.assertEqual(format_inr("1.005"), "₹1.01")
        self.assertEqual(format_inr("1.004"), "₹1.00")


class TestInvoice(unittest.TestCase):
    def make_invoice(self, **overrides):
        kwargs = dict(
            invoice_number="INV-2026-001",
            invoice_date="2026-12-25",
            seller_name="Demo Traders",
            seller_gstin="27ABCDE1234F1Z0",
            seller_address="MG Road, Pune",
            buyer_name="Sample Retail",
            buyer_gstin="09ABCDE1234F1ZY",
            items=[
                LineItem("Widget", qty=2, rate=1000, gst_rate=18, hsn="8471"),
                {"description": "Cable", "qty": 1, "rate": 500, "gst_rate": 18},
            ],
        )
        kwargs.update(overrides)
        return Invoice(**kwargs)

    def test_states_derived_from_gstins(self):
        invoice = self.make_invoice()
        self.assertEqual(invoice.seller_state_code, "27")
        self.assertEqual(invoice.buyer_state_code, "09")
        calc = invoice.calculate()
        self.assertFalse(calc.is_intra_state)
        self.assertEqual(calc.taxable_total, Decimal("2500.00"))
        self.assertEqual(calc.igst_total, Decimal("450.00"))
        self.assertEqual(calc.grand_total, Decimal("2950.00"))
        self.assertEqual(invoice.invoice_date, date(2026, 12, 25))

    def test_explicit_buyer_state_without_gstin(self):
        invoice = self.make_invoice(buyer_gstin=None, buyer_state="Maharashtra")
        self.assertTrue(invoice.calculate().is_intra_state)
        self.assertEqual(invoice.calculate().cgst_total, Decimal("225.00"))

    def test_invalid_invoice_rejected(self):
        with self.assertRaises(ValueError):
            self.make_invoice(seller_gstin="27ABCDE1234F1Z1")
        with self.assertRaises(ValueError):
            self.make_invoice(items=[])
        with self.assertRaises(ValueError):
            self.make_invoice(invoice_date="25-12-2026")

    def test_render_html_inter_state(self):
        html_doc = render_invoice_html(self.make_invoice())
        for fragment in [
            "Demo Traders",
            "27ABCDE1234F1Z0",
            "INV-2026-001",
            "Sample Retail",
            "09ABCDE1234F1ZY",
            "Widget",
            "8471",
            "IGST",
            "₹2,950.00",
            "Two Thousand Nine Hundred Fifty Rupees Only",
            "not tax advice",
        ]:
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, html_doc)
        self.assertNotIn("CGST", html_doc)

    def test_render_html_intra_state_and_escaping(self):
        invoice = self.make_invoice(
            buyer_gstin=None,
            buyer_state="27",
            seller_name="Demo <script>alert(1)</script> Traders",
        )
        html_doc = invoice.render_html()
        self.assertIn("CGST", html_doc)
        self.assertIn("SGST", html_doc)
        self.assertNotIn("<script>alert(1)</script>", html_doc)
        self.assertIn("&lt;script&gt;", html_doc)


if __name__ == "__main__":
    unittest.main()
