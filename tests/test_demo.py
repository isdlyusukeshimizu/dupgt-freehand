"""Use python -m unittest discover -s tests after installation."""
import json
from pathlib import Path
import unittest

from pydantic import ValidationError

from dupgt_agent.catalog import Catalog, Rating
from dupgt_agent.model_adapter import PortableScorer


class BundledModelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.demo = Path(__file__).resolve().parents[1] / "examples" / "demo"
        cls.catalog = Catalog(cls.demo)
        cls.model = PortableScorer(cls.demo / "model.npz")
        cls.catalog.check_dimensions(cls.model)

    def recommend(self, reader="reader-01", candidates=None, excludes=(), updates=()):
        return self.catalog.recommend(self.model, reader, 4, candidates, excludes, updates)["recommendations"]

    def test_agrees_with_original_pytorch_test_meta(self):
        reference = json.loads((self.demo / "reference.json").read_text(encoding="utf-8"))
        for sample in reference["probes"]:
            expected = sample["raw_by_movie"]
            actual = self.recommend(reader=sample["reader_id"])
            self.assertEqual([x["movie_id"] for x in actual], sorted(expected, key=expected.get, reverse=True))
            for row in actual:
                self.assertAlmostEqual(row["score"], expected[row["movie_id"]], delta=1e-5)

    def test_seen_movies_and_shortlist(self):
        self.assertEqual(self.recommend(excludes=["m01"])[0]["movie_id"], "m02")
        self.assertEqual([r["movie_id"] for r in self.recommend(candidates=["m03", "m03"])], ["m03"])
        self.assertEqual(self.recommend(candidates=[]), [])
        self.assertEqual(self.recommend(candidates=["m01"], excludes=["m01"]), [])

    def test_known_ids_and_temporary_updates(self):
        before = self.recommend()
        changes = [Rating(book_id="b01", rating=1), Rating(book_id="b03", rating=5)]
        self.assertNotEqual(self.recommend(updates=changes), before)
        self.assertEqual(self.recommend(), before)
        self.assertEqual(self.catalog.find("books", "古書店", 3)["matches"][0]["id"], "b03")
        with self.assertRaises(ValueError):
            self.recommend(reader="brand-new")
        with self.assertRaises(ValueError):
            self.recommend(candidates=["unknown"])
        with self.assertRaises(ValueError):
            self.recommend(updates=[Rating(book_id="unseen-book", rating=5)])
        with self.assertRaises(ValidationError):
            Rating(book_id="b01", rating=6)
