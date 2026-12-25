"""Tests for flowkaro.reminders. All data is synthetic."""

import unittest
from datetime import date, datetime
from decimal import Decimal

from flowkaro.reminders import (
    BUCKETS,
    DuePayment,
    bucket,
    format_inr,
    parse_dues_csv,
    plan_reminders,
    reminder_message,
)

TODAY = date(2026, 1, 15)


def make_due(**overrides):
    fields = {
        "customer": "Rahul Sharma",
        "phone": "9876543210",
        "amount": 1500,
        "due_date": date(2026, 1, 10),
    }
    fields.update(overrides)
    return DuePayment(**fields)


class TestDuePayment(unittest.TestCase):
    def test_amount_stored_as_decimal(self):
        self.assertEqual(make_due(amount=1500).amount, Decimal("1500"))
        self.assertEqual(make_due(amount=1500.50).amount, Decimal("1500.5"))
        self.assertEqual(make_due(amount="₹1,500").amount, Decimal("1500"))
        self.assertEqual(make_due(amount="Rs. 2,000/-").amount, Decimal("2000"))

    def test_due_date_accepts_strings_and_datetime(self):
        self.assertEqual(make_due(due_date="2026-01-10").due_date, date(2026, 1, 10))
        self.assertEqual(make_due(due_date="10-01-2026").due_date, date(2026, 1, 10))
        self.assertEqual(
            make_due(due_date=datetime(2026, 1, 10, 9, 30)).due_date,
            date(2026, 1, 10),
        )

    def test_invoice_no_optional_and_stripped(self):
        self.assertIsNone(make_due().invoice_no)
        self.assertEqual(make_due(invoice_no=" INV-101 ").invoice_no, "INV-101")
        self.assertIsNone(make_due(invoice_no="  ").invoice_no)

    def test_is_paid(self):
        self.assertFalse(make_due(amount=1).is_paid)
        self.assertTrue(make_due(amount=0).is_paid)
        self.assertTrue(make_due(amount=-500).is_paid)

    def test_invalid_amount_and_date(self):
        with self.assertRaises(ValueError):
            make_due(amount="abc")
        with self.assertRaises(ValueError):
            make_due(due_date="next Friday")


class TestFormatInr(unittest.TestCase):
    def test_indian_grouping(self):
        cases = [
            (0, "₹0"),
            (999, "₹999"),
            (1000, "₹1,000"),
            (1500, "₹1,500"),
            (100000, "₹1,00,000"),
            (1234567, "₹12,34,567"),
            (12345678, "₹1,23,45,678"),
        ]
        for amount, expected in cases:
            with self.subTest(amount=amount):
                self.assertEqual(format_inr(amount), expected)

    def test_paise_and_negative(self):
        self.assertEqual(format_inr("1500.50"), "₹1,500.50")
        self.assertEqual(format_inr(Decimal("99.05")), "₹99.05")
        self.assertEqual(format_inr(-500), "-₹500")


class TestBucket(unittest.TestCase):
    def test_boundaries(self):
        cases = [
            (date(2026, 1, 20), "upcoming"),
            (date(2026, 1, 16), "upcoming"),
            (date(2026, 1, 15), "due_today"),
            (date(2026, 1, 14), "overdue_1_7"),
            (date(2026, 1, 8), "overdue_1_7"),    # exactly 7 days
            (date(2026, 1, 7), "overdue_8_30"),   # 8 days
            (date(2025, 12, 16), "overdue_8_30"),  # exactly 30 days
            (date(2025, 12, 15), "overdue_30_plus"),  # 31 days
            (date(2025, 1, 1), "overdue_30_plus"),
        ]
        for due_date, expected in cases:
            with self.subTest(due_date=due_date):
                self.assertEqual(bucket(make_due(due_date=due_date), TODAY), expected)

    def test_bucket_accepts_plain_date_and_string_today(self):
        self.assertEqual(bucket(date(2026, 1, 15), "15-01-2026"), "due_today")

    def test_all_bucket_names_covered(self):
        produced = {
            bucket(make_due(due_date=d), TODAY)
            for d in (
                date(2026, 2, 1), date(2026, 1, 15), date(2026, 1, 10),
                date(2025, 12, 25), date(2025, 11, 1),
            )
        }
        self.assertEqual(produced, set(BUCKETS))


class TestReminderMessage(unittest.TestCase):
    def test_message_contents(self):
        due = make_due(invoice_no="INV-101")
        message = reminder_message(
            due, "Sharma Salon", upi_id="sharmasalon@okhdfcbank", today=TODAY
        )
        self.assertIn("Rahul Sharma ji", message)
        self.assertIn("₹1,500", message)
        self.assertIn("10 Jan 2026", message)
        self.assertIn("INV-101", message)
        self.assertIn("sharmasalon@okhdfcbank", message)
        self.assertIn("Sharma Salon", message)

    def test_upi_and_invoice_omitted_when_absent(self):
        message = reminder_message(make_due(), "Sharma Salon", today=TODAY)
        self.assertNotIn("UPI", message)
        self.assertNotIn("Invoice", message)

    def test_tone_escalates_by_bucket(self):
        upcoming = reminder_message(
            make_due(due_date=date(2026, 1, 20)), "Demo Store", today=TODAY
        )
        self.assertIn("heads-up", upcoming)
        due_today = reminder_message(
            make_due(due_date=TODAY), "Demo Store", today=TODAY
        )
        self.assertIn("aaj", due_today)
        recent = reminder_message(
            make_due(due_date=date(2026, 1, 12)), "Demo Store", today=TODAY
        )
        self.assertIn("yaad dila", recent)
        older = reminder_message(
            make_due(due_date=date(2025, 12, 25)), "Demo Store", today=TODAY
        )
        self.assertIn("milkar", older)
        oldest = reminder_message(
            make_due(due_date=date(2025, 11, 1)), "Demo Store", today=TODAY
        )
        self.assertIn("solution", oldest)

    def test_never_threatening(self):
        banned = (
            "legal", "court", "police", "action lenge", "last warning",
            "blacklist", "consequences", "warna",
        )
        for due_date in (
            date(2026, 1, 20), TODAY, date(2026, 1, 12),
            date(2025, 12, 25), date(2025, 11, 1),
        ):
            message = reminder_message(
                make_due(due_date=due_date), "Demo Store", today=TODAY
            ).lower()
            for word in banned:
                self.assertNotIn(word, message)

    def test_indian_amount_format_in_message(self):
        message = reminder_message(
            make_due(amount=100000), "Demo Store", today=TODAY
        )
        self.assertIn("₹1,00,000", message)

    def test_paid_due_raises(self):
        with self.assertRaises(ValueError):
            reminder_message(make_due(amount=0), "Demo Store", today=TODAY)


class TestPlanReminders(unittest.TestCase):
    def test_sorted_by_urgency_and_skips_paid(self):
        dues = [
            make_due(customer="Upcoming", due_date=date(2026, 1, 20)),
            make_due(customer="Paid", amount=0, due_date=date(2025, 11, 1)),
            make_due(customer="Oldest", due_date=date(2025, 11, 1)),
            make_due(customer="Today", due_date=TODAY),
            make_due(customer="Recent", due_date=date(2026, 1, 12)),
            make_due(customer="Older", due_date=date(2025, 12, 25)),
            make_due(customer="Credit", amount=-200, due_date=date(2025, 11, 1)),
        ]
        plan = plan_reminders(dues, TODAY, business_name="Demo Store")
        self.assertEqual(
            [item.due.customer for item in plan],
            ["Oldest", "Older", "Recent", "Today", "Upcoming"],
        )
        self.assertEqual(
            [item.bucket for item in plan],
            ["overdue_30_plus", "overdue_8_30", "overdue_1_7",
             "due_today", "upcoming"],
        )

    def test_plan_items_unpack_as_tuples(self):
        plan = plan_reminders([make_due()], TODAY, business_name="Demo Store")
        due, bucket_name, message = plan[0]
        self.assertEqual(due.customer, "Rahul Sharma")
        self.assertEqual(bucket_name, "overdue_1_7")
        self.assertIn("₹1,500", message)

    def test_within_bucket_earliest_and_largest_first(self):
        dues = [
            make_due(customer="SmallLater", amount=100, due_date=date(2026, 1, 12)),
            make_due(customer="BigLater", amount=900, due_date=date(2026, 1, 12)),
            make_due(customer="Earlier", amount=100, due_date=date(2026, 1, 10)),
        ]
        plan = plan_reminders(dues, TODAY)
        self.assertEqual(
            [item.due.customer for item in plan],
            ["Earlier", "BigLater", "SmallLater"],
        )

    def test_empty_input(self):
        self.assertEqual(plan_reminders([], TODAY), [])


class TestParseDuesCsv(unittest.TestCase):
    def test_basic_parse(self):
        text = (
            "customer,phone,amount,due_date,invoice_no\n"
            "Rahul Sharma,9876543210,1500,2026-01-10,INV-101\n"
            "Priya Verma,9811122233,2000,05-01-2026,INV-102\n"
        )
        dues, errors = parse_dues_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(len(dues), 2)
        self.assertEqual(dues[0].customer, "Rahul Sharma")
        self.assertEqual(dues[0].amount, Decimal("1500"))
        self.assertEqual(dues[0].due_date, date(2026, 1, 10))
        self.assertEqual(dues[0].invoice_no, "INV-101")
        self.assertEqual(dues[1].due_date, date(2026, 1, 5))

    def test_amount_with_rupee_and_commas(self):
        text = (
            "customer,phone,amount,due_date\n"
            'Rahul Sharma,9876543210,"₹1,00,000",10-01-2026\n'
            'Priya Verma,9811122233,"Rs. 1,500.50",10/01/2026\n'
        )
        dues, errors = parse_dues_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(dues[0].amount, Decimal("100000"))
        self.assertEqual(dues[1].amount, Decimal("1500.50"))
        self.assertEqual(dues[1].due_date, date(2026, 1, 10))
        self.assertIsNone(dues[0].invoice_no)

    def test_header_order_case_and_aliases(self):
        text = (
            "Invoice,Amount,Name,Mobile,Due Date\n"
            "INV-9,750,Amit Kumar,9811122233,2026-01-10\n"
        )
        dues, errors = parse_dues_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(dues[0].customer, "Amit Kumar")
        self.assertEqual(dues[0].invoice_no, "INV-9")

    def test_row_errors_collected_not_raised(self):
        text = (
            "customer,phone,amount,due_date\n"
            "Good Row,9876543210,1500,2026-01-10\n"
            "Bad Amount,9876543210,abc,2026-01-10\n"
            "Bad Date,9876543210,1500,32-13-2026\n"
            ",9876543210,1500,2026-01-10\n"
            "No Phone,,1500,2026-01-10\n"
            "Also Good,9811122233,500,2026-01-11\n"
        )
        dues, errors = parse_dues_csv(text)
        self.assertEqual([d.customer for d in dues], ["Good Row", "Also Good"])
        self.assertEqual(len(errors), 4)
        self.assertIn("Row 3", errors[0])
        self.assertIn("amount", errors[0])
        self.assertIn("Row 4", errors[1])
        self.assertIn("due_date", errors[1])
        self.assertIn("Row 5", errors[2])
        self.assertIn("Row 6", errors[3])

    def test_blank_lines_skipped(self):
        text = (
            "customer,phone,amount,due_date\n"
            "\n"
            "Rahul Sharma,9876543210,1500,2026-01-10\n"
            "\n"
        )
        dues, errors = parse_dues_csv(text)
        self.assertEqual((len(dues), errors), (1, []))

    def test_missing_header(self):
        dues, errors = parse_dues_csv("customer,phone\nRahul,9876543210\n")
        self.assertEqual(dues, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("amount", errors[0])
        self.assertIn("due_date", errors[0])

    def test_empty_input(self):
        for text in ("", "   \n", None):
            dues, errors = parse_dues_csv(text)
            self.assertEqual(dues, [])
            self.assertEqual(len(errors), 1)

    def test_header_only(self):
        dues, errors = parse_dues_csv("customer,phone,amount,due_date\n")
        self.assertEqual((dues, errors), ([], []))

    def test_zero_amount_row_kept_for_plan_to_skip(self):
        text = (
            "customer,phone,amount,due_date\n"
            "Settled,9876543210,0,2026-01-10\n"
        )
        dues, errors = parse_dues_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(len(dues), 1)
        self.assertEqual(plan_reminders(dues, TODAY), [])


if __name__ == "__main__":
    unittest.main()
