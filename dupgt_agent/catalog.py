"""Resolve external IDs and preserve the original training-time lookup indices."""
from __future__ import annotations

import json
import math
import unicodedata
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, TypeAdapter


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


ID = Annotated[str, Field(min_length=1)]
Stars = Annotated[StrictInt, Field(ge=1, le=5)]


class Rating(Record):
    book_id: ID
    rating: Stars


class Item(Record):
    id: ID
    index: Annotated[StrictInt, Field(ge=0)]
    title: ID


class Reader(Record):
    id: ID
    index: Annotated[StrictInt, Field(ge=0)]
    label: ID
    history: list[Rating]


def indexed(entries, kind):
    by_id = {item.id: item for item in entries}
    if len(by_id) != len(entries) or len({item.index for item in entries}) != len(entries):
        raise ValueError(f"Duplicate ID or model index in {kind}")
    return by_id


def normalized(value: str) -> str:
    return unicodedata.normalize("NFKC", value).strip().casefold()


class Catalog:
    def __init__(self, directory: Path):
        raw = json.loads((directory / "catalog.json").read_text(encoding="utf-8"))
        self.bundle = TypeAdapter(ID).validate_python(raw["bundle"])
        self.books = indexed(TypeAdapter(list[Item]).validate_python(raw["books"]), "books")
        self.movies = indexed(TypeAdapter(list[Item]).validate_python(raw["movies"]), "movies")
        self.readers = indexed(TypeAdapter(list[Reader]).validate_python(raw["users"]), "users")
        if {x.index for x in self.books.values()} & {x.index for x in self.movies.values()}:
            raise ValueError("Source and target item index ranges overlap")
        for reader in self.readers.values():
            if any(entry.book_id not in self.books for entry in reader.history):
                raise ValueError(f"Unknown book ID in saved history of {reader.id}")

    def check_dimensions(self, scorer):
        if any(user.index >= scorer.user_count for user in self.readers.values()):
            raise ValueError("Catalog reader index exceeds the model user table.")
        for collection in (self.books, self.movies):
            if any(item.index >= scorer.item_count for item in collection.values()):
                raise ValueError("Catalog item index exceeds the model item table.")

    def reader(self, reader_id: str):
        if reader_id not in self.readers:
            raise ValueError("Unknown reader_id. Supply a source-trained reader from this bundle.")
        return self.readers[reader_id]

    def find(self, domain: Literal["books", "movies"], query: str, limit: int):
        collection = self.books if domain == "books" else self.movies
        term = normalized(query)
        if not term:
            raise ValueError("Supply a book or movie title, a title fragment, or an external ID.")
        matches = [i for i in collection.values() if term == normalized(i.id) or term in normalized(i.title)]
        matches.sort(key=lambda i: (term not in (normalized(i.title), normalized(i.id)), i.id))
        return {
            "domain": domain, "total_matches": len(matches),
            "matches": [{"id": i.id, "title": i.title} for i in matches[:limit]],
        }

    def profile(self, reader_id: str):
        reader = self.reader(reader_id)
        high = [r for r in reader.history if r.rating >= 4]
        low = [r for r in reader.history if r.rating <= 3]

        def recent(records):
            return [dict(book_id=r.book_id, title=self.books[r.book_id].title, rating=r.rating)
                    for r in records[-20:]]

        return {"bundle": self.bundle, "reader_id": reader.id, "label": reader.label,
                "high_count": len(high), "low_count": len(low),
                "recent_high": recent(high), "recent_low": recent(low)}

    def recommend(self, model, reader_id, top_k, candidate_ids, excluded_ids, book_updates):
        reader = self.reader(reader_id)
        supplied = set()
        for rating in book_updates:
            if rating.book_id not in self.books:
                raise ValueError(f"Unknown book_id: {rating.book_id}")
            if rating.book_id in supplied:
                raise ValueError(f"Repeated book update: {rating.book_id}")
            supplied.add(rating.book_id)
        history = [r for r in reader.history if r.book_id not in supplied] + list(book_updates)
        if not history:
            raise ValueError("No source book ratings are available for this reader.")
        for movie_id in [*(candidate_ids or []), *excluded_ids]:
            if movie_id not in self.movies:
                raise ValueError(f"Unknown movie_id: {movie_id}")
        excluded = set(excluded_ids)
        pool = list(dict.fromkeys(self.movies if candidate_ids is None else candidate_ids))
        candidates = [self.movies[mid] for mid in pool if mid not in excluded]
        inputs = [(self.books[r.book_id].index, r.rating) for r in history]
        values = model.score(reader.index, inputs, [m.index for m in candidates])
        if len(values) != len(candidates) or not all(math.isfinite(v) for v in values):
            raise ValueError("Scorer returned invalid predictions for the supplied weights.")
        scores = list(zip(candidates, values))
        scores.sort(key=lambda pair: (-pair[1], pair[0].id))
        ranked = [
            {"rank": n, "movie_id": movie.id, "title": movie.title, "score": round(float(score), 6)}
            for n, (movie, score) in enumerate(scores[:top_k], 1)
        ]
        display = "\n".join(f'{r["rank"]}位『{r["title"]}』（予測評価 {r["score"]:.2f}）' for r in ranked)
        return {"bundle": self.bundle, "model": "DUPGT-CDR", "reader_id": reader.id,
                "candidate_count": len(candidates), "applied_book_updates": len(book_updates),
                "score_type": "raw_predicted_rating",
                "recommendations": ranked,
                "ranking_ja": display or "条件に合う候補はありません。"}
