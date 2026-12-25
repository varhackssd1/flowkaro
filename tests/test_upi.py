"""Tests for flowkaro.upi. All VPAs/numbers below are synthetic."""

import unittest
from decimal import Decimal
from urllib.parse import parse_qsl, urlsplit

from flowkaro.upi import (
    QRCodeUnavailableError,
    build_upi_link,
    build_whatsapp_link,
    normalise_indian_phone,
    parse_upi_link,
    parse_vpa,
    qr_svg,
    validate_vpa,
)


class TestValidateVPA(unittest.TestCase):
    def test_valid_vpas(self):
        for vpa in [
            "myshop@okhdfcbank",
            "demo.store@okaxis",
            "9876543210@paytm",
            "first_last-1@ybl",
            "ab@upi",
            "Shop.Name99@okicici",
        ]:
            with self.subTest(vpa=vpa):
                self.assertTrue(validate_vpa(vpa))

    def test_invalid_vpas(self):
        for vpa in [
            "",
            "no-at-sign",
            "two@@handles",
            "@okbank",              # empty username
            "a@okbank",             # username too short
            "myshop@",              # empty handle
            "myshop@1bank",         # handle must start with a letter
            "myshop@b",             # handle too short
            ".myshop@okbank",       # leading dot
            "myshop.@okbank",       # trailing dot
            "my..shop@okbank",      # consecutive dots
            "my shop@okbank",       # space
            "myshop@ok bank",
            "myshop#1@okbank",
            None,
            12345,
        ]:
            with self.subTest(vpa=vpa):
                self.assertFalse(validate_vpa(vpa))

    def test_parse_vpa(self):
        self.assertEqual(parse_vpa("myshop@okhdfcbank"),
                         ("myshop", "okhdfcbank"))
        with self.assertRaises(ValueError):
            parse_vpa("not-a-vpa")


class TestBuildUPILink(unittest.TestCase):
    def test_basic_link(self):
        link = build_upi_link("myshop@okhdfcbank", "My Shop", amount=499)
        self.assertTrue(link.startswith("upi://pay?"))
        params = dict(parse_qsl(urlsplit(link).query))
        self.assertEqual(params["pa"], "myshop@okhdfcbank")
        self.assertEqual(params["pn"], "My Shop")
        self.assertEqual(params["am"], "499.00")
        self.assertEqual(params["cu"], "INR")

    def test_amount_formatting(self):
        for amount, expected in [
            (1, "1.00"),
            ("10.5", "10.50"),
            (Decimal("0.01"), "0.01"),
            (123456.78, "123456.78"),
        ]:
            with self.subTest(amount=amount):
                link = build_upi_link("myshop@upi", "Shop", amount=amount)
                params = dict(parse_qsl(urlsplit(link).query))
                self.assertEqual(params["am"], expected)

    def test_open_amount_link_omits_am(self):
        link = build_upi_link("myshop@upi", "My Shop")
        params = dict(parse_qsl(urlsplit(link).query))
        self.assertNotIn("am", params)
        self.assertEqual(params["cu"], "INR")

    def test_note_and_txn_ref_encoded(self):
        link = build_upi_link(
            "myshop@upi", "My Shop & Co", amount="250.00",
            note="Invoice INV-1 payment", txn_ref="INV-2026-001",
        )
        # Spaces are %20 (not +) and specials are percent-encoded.
        self.assertIn("My%20Shop%20%26%20Co", link)
        self.assertNotIn("+", link)
        params = dict(parse_qsl(urlsplit(link).query))
        self.assertEqual(params["pn"], "My Shop & Co")
        self.assertEqual(params["tn"], "Invoice INV-1 payment")
        self.assertEqual(params["tr"], "INV-2026-001")

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            build_upi_link("not-a-vpa", "Shop")
        with self.assertRaises(ValueError):
            build_upi_link("myshop@upi", "")
        with self.assertRaises(ValueError):
            build_upi_link("myshop@upi", "Shop", amount=0)
        with self.assertRaises(ValueError):
            build_upi_link("myshop@upi", "Shop", amount=-10)
        with self.assertRaises(ValueError):
            build_upi_link("myshop@upi", "Shop", amount="10.123")
        with self.assertRaises(ValueError):
            build_upi_link("myshop@upi", "Shop", amount="abc")
        with self.assertRaises(ValueError):
            build_upi_link("myshop@upi", "Shop", currency="USD")
        with self.assertRaises(ValueError):
            build_upi_link("myshop@upi", "Shop", txn_ref="has spaces!")
        with self.assertRaises(ValueError):
            build_upi_link("myshop@upi", "Shop", txn_ref="x" * 36)
        with self.assertRaises(ValueError):
            build_upi_link("myshop@upi", "Shop", note="   ")


class TestParseUPILink(unittest.TestCase):
    def test_round_trip_full(self):
        link = build_upi_link(
            "demo.store@okaxis", "Demo Store", amount="1234.50",
            note="Order #42", txn_ref="ORD-42",
        )
        parsed = parse_upi_link(link)
        self.assertEqual(parsed["vpa"], "demo.store@okaxis")
        self.assertEqual(parsed["payee_name"], "Demo Store")
        self.assertEqual(parsed["amount"], Decimal("1234.50"))
        self.assertEqual(parsed["currency"], "INR")
        self.assertEqual(parsed["note"], "Order #42")
        self.assertEqual(parsed["txn_ref"], "ORD-42")

    def test_round_trip_open_amount(self):
        parsed = parse_upi_link(build_upi_link("myshop@upi", "My Shop"))
        self.assertIsNone(parsed["amount"])
        self.assertIsNone(parsed["note"])
        self.assertIsNone(parsed["txn_ref"])
        self.assertEqual(parsed["currency"], "INR")

    def test_parse_external_style_link(self):
        parsed = parse_upi_link(
            "upi://pay?pa=9876543210%40paytm&pn=Demo&am=99&cu=INR"
        )
        self.assertEqual(parsed["vpa"], "9876543210@paytm")
        self.assertEqual(parsed["amount"], Decimal("99.00"))

    def test_invalid_links(self):
        for link in [
            "",
            "https://example.com/pay?pa=myshop@upi",
            "upi://collect?pa=myshop@upi",
            "upi://pay?pn=NoVpa",
            "upi://pay?pa=not-a-vpa&pn=Shop",
            "upi://pay?pa=myshop@upi&am=-5",
            "upi://pay?pa=myshop@upi&am=10.123",
            "upi://pay?pa=myshop@upi&cu=USD",
            None,
        ]:
            with self.subTest(link=link):
                with self.assertRaises(ValueError):
                    parse_upi_link(link)


class TestWhatsAppLink(unittest.TestCase):
    def test_normalisation_forms(self):
        expected = "919876543210"
        for phone in [
            "9876543210",
            "+919876543210",
            "+91 98765 43210",
            "91-98765-43210",
            "09876543210",
            "0 98765 43210",
            "(+91) 9876543210",
            9876543210,
        ]:
            with self.subTest(phone=phone):
                self.assertEqual(normalise_indian_phone(phone), expected)

    def test_link_without_message(self):
        self.assertEqual(
            build_whatsapp_link("+91 98765 43210"),
            "https://wa.me/919876543210",
        )

    def test_link_with_message(self):
        link = build_whatsapp_link(
            "9876543210", "Hi! Your order #42 is ready & packed."
        )
        self.assertTrue(link.startswith("https://wa.me/919876543210?text="))
        self.assertIn("Hi%21%20Your%20order%20%2342", link)
        self.assertIn("%26", link)
        self.assertNotIn(" ", link)

    def test_invalid_numbers(self):
        for phone in [
            "",
            "1234567890",       # starts with 1
            "5876543210",       # starts with 5
            "987654321",        # 9 digits
            "98765432109",      # 11 digits not starting with 0
            "+1 415 555 0132",  # not Indian
            "abcdefghij",
            "+91 12345 67890",  # national part starts with 1
            None,
        ]:
            with self.subTest(phone=phone):
                with self.assertRaises(ValueError):
                    build_whatsapp_link(phone)


class TestQRSvg(unittest.TestCase):
    def test_qr_svg_or_clear_import_error(self):
        link = build_upi_link("myshop@upi", "My Shop", amount=100)
        try:
            svg = qr_svg(link)
        except QRCodeUnavailableError as exc:
            # No QR library installed: the error must say how to get one,
            # and must be catchable as a plain ImportError.
            self.assertIsInstance(exc, ImportError)
            self.assertIn("pip install", str(exc))
        else:
            self.assertIn("<svg", svg)

    def test_qr_svg_rejects_empty_data(self):
        with self.assertRaises(ValueError):
            qr_svg("")


if __name__ == "__main__":
    unittest.main()
