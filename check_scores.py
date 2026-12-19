"""Compare unrounded NumPy predictions with the exported PyTorch eval outputs."""
import json
from pathlib import Path

from dupgt_agent.catalog import Catalog
from dupgt_agent.model_adapter import PortableScorer


def verify():
    bundle = Path(__file__).resolve().parent / "examples" / "demo"
    catalog = Catalog(bundle)
    scorer = PortableScorer(bundle / "model.npz")
    catalog.check_dimensions(scorer)
    reference = json.loads((bundle / "reference.json").read_text(encoding="utf-8"))
    errors = []
    for case in reference["probes"]:
        reader = catalog.reader(case["reader_id"])
        history = [(catalog.books[r.book_id].index, r.rating) for r in reader.history]
        ids = list(catalog.movies)
        movie_indices = [catalog.movies[mid].index for mid in ids]
        predictions = scorer.score(reader.index, history, movie_indices)
        expected = case["raw_by_movie"]
        if set(expected) != set(ids):
            raise ValueError("The training reference and catalog use different movie IDs.")
        for mid, actual in zip(ids, predictions, strict=True):
            error = abs(actual - expected[mid])
            errors.append(error)
            print(f"{reader.id} {mid}  PyTorch={expected[mid]:.8f}  NumPy={actual:.8f}")
    print(f"{len(errors)} 件の最大絶対誤差 = {max(errors):.8g}")
    if max(errors) > 1e-5:
        raise ValueError("The results differ by more than the demo tolerance.")


if __name__ == "__main__":
    verify()
