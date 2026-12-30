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
