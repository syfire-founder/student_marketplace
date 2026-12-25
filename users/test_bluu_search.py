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
