"""Tests for flowkaro.whatsapp. All data is synthetic."""

import unittest
from dataclasses import FrozenInstanceError
from urllib.parse import unquote

from flowkaro.whatsapp import (
    CATEGORIES,
    TEMPLATES,
    Template,
    build_whatsapp_link,
    get_template,
    list_templates,
    normalise_indian_phone,
    render,
    wa_link,
)


class TestRegistry(unittest.TestCase):
    def test_thirty_templates(self):
        self.assertEqual(len(TEMPLATES), 30)
        self.assertEqual(len(list_templates()), 30)

    def test_category_counts(self):
        expected = {"universal": 10, "clinic": 7, "salon": 7, "coaching": 6}
        self.assertEqual(set(CATEGORIES), set(expected))
        for category, count in expected.items():
            with self.subTest(category=category):
                templates = list_templates(category)
                self.assertEqual(len(templates), count)
                self.assertTrue(all(t.category == category for t in templates))

    def test_ids_unique_and_prefixed_by_category(self):
        ids = [t.id for t in list_templates()]
        self.assertEqual(len(ids), len(set(ids)))
        for template in list_templates():
            self.assertTrue(template.id.startswith(template.category + "_"))
            self.assertIs(TEMPLATES[template.id], template)

    def test_no_bracket_placeholders_left(self):
        # The pack's [brackets] must all have become {placeholders}.
        for template in list_templates():
            with self.subTest(id=template.id):
                self.assertNotIn("[", template.body)
                self.assertNotIn("]", template.body)
                self.assertTrue(template.title)
                self.assertTrue(template.body.strip())

    def test_placeholders_are_valid_names(self):
        for template in list_templates():
            for name in template.placeholders:
                self.assertTrue(name.isidentifier(), (template.id, name))

    def test_every_template_renders_with_dummy_values(self):
        for template in list_templates():
            with self.subTest(id=template.id):
                values = {name: "X" for name in template.placeholders}
                rendered = render(template, **values)
                self.assertNotIn("{", rendered)
                self.assertNotIn("}", rendered)

    def test_list_templates_category_case_insensitive(self):
        self.assertEqual(
            [t.id for t in list_templates("Clinic")],
            [t.id for t in list_templates("clinic")],
        )

    def test_list_templates_unknown_category(self):
        with self.assertRaises(ValueError) as ctx:
            list_templates("restaurant")
        self.assertIn("restaurant", str(ctx.exception))
        self.assertIn("clinic", str(ctx.exception))

    def test_list_templates_returns_copy(self):
        templates = list_templates()
        templates.clear()
        self.assertEqual(len(list_templates()), 30)

    def test_template_is_frozen(self):
        template = get_template("universal_greeting")
        with self.assertRaises(FrozenInstanceError):
            template.body = "changed"


class TestGetAndRender(unittest.TestCase):
    def test_get_template(self):
        template = get_template("salon_booking")
        self.assertIsInstance(template, Template)
        self.assertEqual(template.category, "salon")
        self.assertEqual(template.title, "Booking")

    def test_get_template_unknown_id(self):
        with self.assertRaises(KeyError) as ctx:
            get_template("nope")
        self.assertIn("nope", str(ctx.exception))

    def test_get_template_unambiguous_short_name(self):
        self.assertEqual(get_template("greeting").id, "universal_greeting")
        self.assertIn(
            "Demo Store", render("greeting", business="Demo Store")
        )

    def test_get_template_ambiguous_short_name(self):
        with self.assertRaises(KeyError) as ctx:
            get_template("confirm")
        message = str(ctx.exception)
        self.assertIn("clinic_confirm", message)
        self.assertIn("salon_confirm", message)

    def test_render_by_id(self):
        message = render("universal_greeting", business="Sharma Salon")
        self.assertIn("Sharma Salon mein swagat hai", message)

    def test_render_by_object_and_method(self):
        template = get_template("clinic_fees")
        self.assertIn("₹500", render(template, fees=500))
        self.assertIn("₹500", template.render(fees="500"))

    def test_render_no_placeholders(self):
        message = render("universal_thank_you")
        self.assertIn("Dhanyavaad", message)

    def test_render_missing_placeholder_names_it(self):
        with self.assertRaises(ValueError) as ctx:
            render("universal_greeting")
        self.assertIn("{business}", str(ctx.exception))

    def test_render_missing_lists_every_missing_placeholder(self):
        with self.assertRaises(ValueError) as ctx:
            render("universal_offer", service="Haircut")
        message = str(ctx.exception)
        self.assertIn("{discount_percent}", message)
        self.assertIn("{date}", message)
        self.assertNotIn("{service}", message)

    def test_render_extra_values_ignored(self):
        message = render(
            "universal_greeting", business="Demo Store", unused="whatever"
        )
        self.assertIn("Demo Store", message)

    def test_render_distinct_price_placeholders(self):
        # The pack had three [X] prices; each must be fillable separately.
        message = render(
            "salon_price_list",
            haircut_price=299,
            facial_price=999,
            colour_price=1499,
        )
        self.assertIn("Haircut ₹299", message)
        self.assertIn("Facial ₹999", message)
        self.assertIn("Colour ₹1499", message)

    def test_render_parent_update_scores(self):
        message = render(
            "coaching_parent_update",
            student="Aarav",
            score=18,
            total_score=20,
            topics="algebra",
        )
        self.assertIn("18/20", message)

    def test_render_wrong_type(self):
        with self.assertRaises(TypeError):
            render(123)

    def test_placeholders_order_and_dedup(self):
        template = Template(
            id="x", category="universal", title="X",
            body="{b} then {a} then {b} again",
        )
        self.assertEqual(template.placeholders, ("b", "a"))


class TestPhoneNormalisation(unittest.TestCase):
    def test_accepted_formats(self):
        cases = [
            "9876543210",
            "98765 43210",
            "98765-43210",
            "+91 98765 43210",
            "+91-98765-43210",
            "+919876543210",
            "91 9876543210",
            "919876543210",
            "09876543210",
            "0 98765 43210",
            "(+91) 98765 43210",
            "0091 98765 43210",
            9876543210,
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                self.assertEqual(normalise_indian_phone(raw), "919876543210")

    def test_rejected_numbers(self):
        cases = [
            "",
            "   ",
            None,
            "12345",
            "987654321",        # 9 digits
            "98765432109",      # 11 digits, no trunk 0
            "1234567890",       # does not start 6-9
            "5876543210",       # does not start 6-9
            "+1 415 555 0132",  # foreign
            "abcdefghij",
            "98765abc10",
            "011-4155-1234",    # landline-style
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    normalise_indian_phone(raw)


class TestWaLink(unittest.TestCase):
    def test_link_without_message(self):
        self.assertEqual(wa_link("98765 43210"), "https://wa.me/919876543210")

    def test_link_with_message_is_encoded(self):
        link = wa_link("+91 98765 43210", "Hi, mujhe details chahiye & price?")
        self.assertTrue(link.startswith("https://wa.me/919876543210?text="))
        encoded = link.split("?text=", 1)[1]
        self.assertNotIn(" ", encoded)
        self.assertNotIn("&", encoded)
        self.assertEqual(unquote(encoded), "Hi, mujhe details chahiye & price?")

    def test_link_with_unicode_message(self):
        link = wa_link("9876543210", "Namaste 🙏")
        self.assertEqual(unquote(link.split("?text=", 1)[1]), "Namaste 🙏")

    def test_build_whatsapp_link_alias(self):
        self.assertEqual(
            build_whatsapp_link("9876543210", "Hi"),
            wa_link("9876543210", "Hi"),
        )

    def test_link_invalid_phone(self):
        with self.assertRaises(ValueError):
            wa_link("12345", "Hi")


if __name__ == "__main__":
    unittest.main()
