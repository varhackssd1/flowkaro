"""Tests for flowkaro.leads. All data is synthetic."""

import unittest
from datetime import date, timedelta

from flowkaro.leads import (
    ALLOWED_STATUSES,
    Lead,
    LeadTracker,
    parse_lead_message,
)

TODAY = date(2026, 1, 15)


def make_lead(**overrides):
    fields = {
        "name": "Rahul Sharma",
        "phone": "9876543210",
        "need": "Haircut booking",
        "source": "whatsapp",
        "status": "new",
        "created": TODAY,
        "follow_up": TODAY,
    }
    fields.update(overrides)
    return Lead(**fields)


class TestLead(unittest.TestCase):
    def test_defaults(self):
        lead = Lead()
        self.assertEqual(lead.status, "new")
        self.assertEqual(lead.source, "whatsapp")
        self.assertEqual(lead.created, date.today())
        self.assertIsNone(lead.follow_up)

    def test_status_normalised_and_validated(self):
        self.assertEqual(make_lead(status=" Booked ").status, "booked")
        for status in ALLOWED_STATUSES:
            self.assertEqual(make_lead(status=status).status, status)
        with self.assertRaises(ValueError) as ctx:
            make_lead(status="interested")
        self.assertIn("interested", str(ctx.exception))

    def test_dates_accept_strings(self):
        lead = make_lead(created="2026-01-15", follow_up="16-01-2026")
        self.assertEqual(lead.created, date(2026, 1, 15))
        self.assertEqual(lead.follow_up, date(2026, 1, 16))
        self.assertIsNone(make_lead(follow_up="").follow_up)
        with self.assertRaises(ValueError):
            make_lead(created="yesterday")

    def test_fields_stripped(self):
        lead = make_lead(name="  Rahul Sharma ", need=" Haircut ")
        self.assertEqual(lead.name, "Rahul Sharma")
        self.assertEqual(lead.need, "Haircut")


class TestParseLeadMessage(unittest.TestCase):
    def test_hinglish_message(self):
        lead = parse_lead_message(
            "Hi, mera naam Rahul Sharma hai. Mujhe haircut book karna "
            "hai. Mera number 98765 43210 hai.",
            today=TODAY,
        )
        self.assertEqual(lead.name, "Rahul Sharma")
        self.assertEqual(lead.phone, "9876543210")
        self.assertIn("haircut book karna hai", lead.need)
        self.assertNotIn("98765", lead.need)
        self.assertNotIn("Rahul", lead.need)
        self.assertEqual(lead.status, "new")
        self.assertEqual(lead.created, TODAY)
        self.assertEqual(lead.follow_up, TODAY + timedelta(days=1))

    def test_english_message(self):
        lead = parse_lead_message(
            "My name is Priya Verma, I want a facial appointment this "
            "Sunday. Call me on +91 98111 22233",
            today=TODAY,
        )
        self.assertEqual(lead.name, "Priya Verma")
        self.assertEqual(lead.phone, "9811122233")
        self.assertIn("facial appointment", lead.need)

    def test_main_hoon_hint(self):
        lead = parse_lead_message(
            "Namaste, main Amit hoon, class 10 maths fees bataiye 9811122233",
            today=TODAY,
        )
        self.assertEqual(lead.name, "Amit")
        self.assertEqual(lead.phone, "9811122233")
        self.assertIn("maths fees", lead.need)

    def test_i_am_hint(self):
        lead = parse_lead_message(
            "Hello I am Sneha, dental checkup ke liye appointment "
            "chahiye, number 09876543210",
            today=TODAY,
        )
        self.assertEqual(lead.name, "Sneha")
        self.assertEqual(lead.phone, "9876543210")
        self.assertIn("dental checkup", lead.need)

    def test_lowercase_name_title_cased(self):
        lead = parse_lead_message(
            "mera naam rahul sharma hai aur mujhe gym membership "
            "chahiye 9876543210",
            today=TODAY,
        )
        self.assertEqual(lead.name, "Rahul Sharma")
        self.assertIn("gym membership", lead.need)

    def test_phone_formats(self):
        cases = [
            "9876543210",
            "98765 43210",
            "98765-43210",
            "+91 98765 43210",
            "+919876543210",
            "91 9876543210",
            "919876543210",
            "09876543210",
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                lead = parse_lead_message(f"Haircut chahiye, {raw}", today=TODAY)
                self.assertEqual(lead.phone, "9876543210")

    def test_no_phone_no_name(self):
        lead = parse_lead_message(
            "Mujhe bridal package ki price chahiye", today=TODAY
        )
        self.assertEqual(lead.name, "")
        self.assertEqual(lead.phone, "")
        self.assertEqual(lead.need, "Mujhe bridal package ki price chahiye")
        self.assertEqual(lead.status, "new")

    def test_long_digit_string_not_a_phone(self):
        lead = parse_lead_message(
            "Mera order id 123456789012 hai, haircut bhi chahiye",
            today=TODAY,
        )
        self.assertEqual(lead.phone, "")

    def test_source_parameter(self):
        lead = parse_lead_message(
            "Haircut chahiye 9876543210", source="instagram", today=TODAY
        )
        self.assertEqual(lead.source, "instagram")

    def test_empty_and_wrong_type(self):
        lead = parse_lead_message("", today=TODAY)
        self.assertEqual((lead.name, lead.phone, lead.need), ("", "", ""))
        with self.assertRaises(TypeError):
            parse_lead_message(None)


class TestLeadTracker(unittest.TestCase):
    def test_add_len_iter(self):
        tracker = LeadTracker()
        lead = tracker.add(make_lead())
        tracker.add(make_lead(name="Priya Verma", phone="9811122233"))
        self.assertEqual(len(tracker), 2)
        self.assertEqual(list(tracker)[0], lead)
        self.assertEqual(len(tracker.leads), 2)
        with self.assertRaises(TypeError):
            tracker.add("not a lead")

    def test_init_with_leads(self):
        tracker = LeadTracker([make_lead(), make_lead(phone="9811122233")])
        self.assertEqual(len(tracker), 2)

    def test_set_status_by_phone_variants(self):
        tracker = LeadTracker([make_lead()])
        lead = tracker.set_status("+91 98765 43210", "contacted")
        self.assertEqual(lead.status, "contacted")
        tracker.set_status("09876543210", "BOOKED")
        self.assertEqual(tracker.leads[0].status, "booked")

    def test_set_status_all_allowed(self):
        tracker = LeadTracker([make_lead()])
        for status in ALLOWED_STATUSES:
            self.assertEqual(
                tracker.set_status("9876543210", status).status, status
            )

    def test_set_status_errors(self):
        tracker = LeadTracker([make_lead()])
        with self.assertRaises(ValueError):
            tracker.set_status("9876543210", "interested")
        with self.assertRaises(KeyError):
            tracker.set_status("9811122233", "booked")

    def test_find_by_phone(self):
        tracker = LeadTracker([make_lead()])
        self.assertIsNotNone(tracker.find_by_phone("91 9876543210"))
        self.assertIsNone(tracker.find_by_phone("9811122233"))
        self.assertIsNone(tracker.find_by_phone(""))

    def test_due_followups(self):
        tracker = LeadTracker([
            make_lead(name="Due Today", phone="9876543210",
                      follow_up=TODAY, status="new"),
            make_lead(name="Overdue", phone="9811122233",
                      follow_up=TODAY - timedelta(days=3), status="contacted"),
            make_lead(name="Future", phone="9811122244",
                      follow_up=TODAY + timedelta(days=2), status="new"),
            make_lead(name="No Date", phone="9811122255",
                      follow_up=None, status="new"),
            make_lead(name="Done", phone="9811122266",
                      follow_up=TODAY - timedelta(days=1), status="done"),
            make_lead(name="Lost", phone="9811122277",
                      follow_up=TODAY - timedelta(days=1), status="lost"),
            make_lead(name="Booked", phone="9811122288",
                      follow_up=TODAY, status="booked"),
        ])
        due = tracker.due_followups(TODAY)
        self.assertEqual(
            [lead.name for lead in due], ["Overdue", "Booked", "Due Today"]
        )


class TestCsvRoundTrip(unittest.TestCase):
    def test_round_trip(self):
        tracker = LeadTracker([
            make_lead(need="Haircut, beard trim", status="booked"),
            make_lead(
                name="Priya Verma", phone="9811122233",
                need='Bridal package "premium"', source="instagram",
                status="contacted", follow_up=None,
            ),
            make_lead(
                name="", phone="", need="Price enquiry",
                status="lost", follow_up=date(2026, 2, 1),
            ),
        ])
        restored = LeadTracker.from_csv(tracker.to_csv())
        self.assertEqual(restored.leads, tracker.leads)

    def test_csv_headers_and_dates(self):
        text = LeadTracker([make_lead()]).to_csv()
        lines = text.strip().splitlines()
        self.assertEqual(
            lines[0], "name,phone,need,source,status,created,follow_up"
        )
        self.assertIn("2026-01-15", lines[1])

    def test_empty_tracker_round_trip(self):
        tracker = LeadTracker()
        self.assertEqual(len(LeadTracker.from_csv(tracker.to_csv())), 0)
        self.assertEqual(len(LeadTracker.from_csv("")), 0)

    def test_from_csv_flexible_headers(self):
        text = (
            "Phone,Name,Status,Need\n"
            "9876543210,Rahul Sharma,contacted,Haircut\n"
        )
        tracker = LeadTracker.from_csv(text)
        self.assertEqual(len(tracker), 1)
        lead = tracker.leads[0]
        self.assertEqual((lead.name, lead.status), ("Rahul Sharma", "contacted"))
        self.assertEqual(lead.source, "whatsapp")
        self.assertIsNone(lead.follow_up)

    def test_from_csv_bad_row_names_row(self):
        text = (
            "name,phone,need,source,status,created,follow_up\n"
            "Rahul Sharma,9876543210,Haircut,whatsapp,interested,"
            "2026-01-15,\n"
        )
        with self.assertRaises(ValueError) as ctx:
            LeadTracker.from_csv(text)
        self.assertIn("Row 2", str(ctx.exception))

    def test_from_csv_missing_required_headers(self):
        with self.assertRaises(ValueError):
            LeadTracker.from_csv("need,status\nHaircut,new\n")


if __name__ == "__main__":
    unittest.main()
