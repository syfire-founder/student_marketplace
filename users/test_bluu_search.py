from django.test import SimpleTestCase
from .bluu_search import search_terms, rank_matches


class BluuSearchTests(SimpleTestCase):
    def test_description_terms(self):
        self.assertEqual(search_terms("I need someone who can fix phones"), {"repair", "phone"})

    def test_rank(self):
        results = rank_matches(["Phone repair", "Phone cases", "Laptop"], {"phone", "repair"},
                               [(5, lambda item: item)])
        self.assertEqual(results[0], "Phone repair")
        self.assertNotIn("Laptop", results)

    def test_repair_excludes_accessories(self):
        from .bluu_search import repair_matches
        terms = search_terms("someone who can fix my phone")
        self.assertTrue(repair_matches(terms, "Phone screen repair"))
        self.assertFalse(repair_matches(terms, "Phone charger"))
        self.assertFalse(repair_matches(terms, "Laptop repair"))

    def test_battery_replacement(self):
        from .bluu_search import repair_matches
        terms = search_terms("someone who can fix my phone")
        self.assertTrue(repair_matches(terms, "Phone battery replacement"))
        self.assertTrue(repair_matches(terms, "Phone battery eplacement"))
        self.assertFalse(repair_matches(terms, "Phone battery charger"))
        self.assertFalse(repair_matches(terms, "Laptop battery replacement"))

    def test_explicit_repair_title_when_listing_type_is_product(self):
        from types import SimpleNamespace
        from .bluu_search import filter_repair_results
        item = SimpleNamespace(name="Phone battery replacement", description="",
                               category_id=None, listing_type="product", business_id=1)
        products, _ = filter_repair_results(search_terms("someone who can fix my phone"), [item], [])
        self.assertEqual(products, [item])

    def test_natural_problem_intents(self):
        from .bluu_search import query_terms
        self.assertEqual(query_terms("my phone battery dies quickly"), {"phone", "battery", "repair"})
        self.assertEqual(query_terms("cracked phone display"), {"phone", "screen", "repair"})
        self.assertEqual(query_terms("repIar my mobile"), {"repair", "phone"})
        self.assertNotIn("repair", query_terms("phone charger"))
        self.assertIn("replace", query_terms("phone battery eplacement"))

    def test_food_intent(self):
        from decimal import Decimal
        from .bluu_search import query_terms, food_preferences
        self.assertIn("food", query_terms("I'm hungry"))
        self.assertIn("food", query_terms("I need affordable food"))
        prefs = food_preferences("food in portions under ₦2,000")
        self.assertEqual(prefs["budget"], Decimal("2000"))
        self.assertTrue(prefs["portion"])
        self.assertTrue(food_preferences("affordable lunch")["affordable"])
        self.assertIsNone(food_preferences("phone repair"))

    def test_hunger_discovers_meals(self):
        from .bluu_search import query_terms, rank_matches, document_terms, request_summary
        self.assertEqual(query_terms("I'm hungry"), {"food"})
        self.assertIn("food", document_terms("Jollof rice and chicken"))
        self.assertEqual(rank_matches(["Phone charger", "Jollof rice"], {"food"},
            [(5, lambda x: x)]), ['Jollof rice'])
        self.assertEqual(request_summary("I'm hungry"), "a meal")
