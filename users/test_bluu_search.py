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
