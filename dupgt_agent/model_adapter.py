"""CPU inference for the original DUPGT-CDR test_meta stage, using exported weights.

User and item indices are the indices from the matching training run. The caller
is responsible for checking source/target vocabulary membership in its catalog.
"""
from numbers import Integral
from pathlib import Path

import numpy as np


def _index(value, limit: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, Integral) or not 0 <= value < limit:
        raise ValueError(f"{label} must be an integer in [0, {limit}).")
    return int(value)


def _elu(x):
    # Avoid evaluating exp() for large positive activations.
    return np.maximum(x, 0) + np.float32(0.8) * np.expm1(np.minimum(x, 0))


def _sigmoid(x):
    magnitude = np.exp(-np.abs(x))
    return np.where(x >= 0, 1 / (1 + magnitude), magnitude / (1 + magnitude))


class PortableScorer:
    """Evaluate a trained original model in inference mode, with dropout disabled."""

    def __init__(self, checkpoint: Path | str):
        self._weights = {}
        with np.load(checkpoint, allow_pickle=False) as archive:
            def read(key, shape):
                if key not in archive.files:
                    raise ValueError(f"Missing model parameter: {key}")
                array = archive[key]
                if array.dtype != np.float32 or array.ndim != len(shape) or any(
                    expected is not None and actual != expected
                    for actual, expected in zip(array.shape, shape)
                ):
                    raise ValueError(f"Unexpected dtype or dimensions for {key}: {array.dtype}, {array.shape}")
                if not np.isfinite(array).all():
                    raise ValueError(f"Nonfinite parameter in {key}")
                self._weights[key] = array
                return array.shape

            self.user_count, d = read("src_model.uid_embedding.weight", (None, None))
            nitems, _ = read("src_model.iid_embedding.weight", (None, d))
            read("tgt_model.iid_embedding.weight", (nitems, d))
            self.item_count = nitems - 1  # final embedding is the empty-list sentinel
            self.embedding_dim = d
            if self.user_count < 1 or self.item_count < 1 or d < 2:
                raise ValueError("Invalid embedding table dimensions.")

            def linear(prefix, inputs, outputs, bias=True):
                read(prefix + ".weight", (outputs, inputs))
                if bias:
                    read(prefix + ".bias", (outputs,))

            for branch in ("high", "low"):
                prefix = "dupgt.bridging_" + branch
                for layer, width_in, width_out in ((0, d, 7), (3, 7, 4), (6, 4, 2), (9, 2, 1)):
                    linear(f"{prefix}.event_K.{layer}", width_in, width_out, bias=layer != 9)
                for layer, width_in, width_out in ((0, d, 25), (3, 25, 50), (6, 50, 75), (9, 75, d*d)):
                    linear(f"{prefix}.decoder.{layer}", width_in, width_out)

            gate = "dupgt.gating_mlp"
            for name, width in (("H", d*d), ("L", d*d), ("U", d), ("I", d), ("D", d*d)):
                linear(f"{gate}.proj.{name}.0", width, 256)
            read(gate + ".norm.weight", (640,))
            read(gate + ".norm.bias", (640,))
            for layer, width_in, width_out in ((0, 640, 384), (3, 384, 384), (6, 384, 384), (8, 384, 1)):
                linear(f"{gate}.net.{layer}", width_in, width_out)

    def _linear(self, x, prefix):
        result = x @ self._weights[prefix + ".weight"].T
        bias = self._weights.get(prefix + ".bias")
        return result if bias is None else result + bias

    def _branch(self, items, branch):
        # Upstream Run.seq_extractor('[]') produces [iid_all], and Keras
        # truncates from the front and pads with zeroes on the right.
        keep = items[-20:] or [self.item_count]
        indices = np.zeros(20, dtype=np.int64)
        indices[:len(keep)] = keep
        embeddings = self._weights["src_model.iid_embedding.weight"][indices]
        prefix = f"dupgt.bridging_{branch}"
        x = embeddings
        for layer in (0, 3, 6):
            x = _elu(self._linear(x, f"{prefix}.event_K.{layer}"))
        logits = self._linear(x, f"{prefix}.event_K.9")[:, 0]
        logits -= (indices == 0).astype(np.float32) * np.float32(1e8)
        attention = np.exp(logits - logits.max())
        x = (embeddings * (attention / attention.sum())[:, None]).sum(axis=0)
        for layer in (0, 3, 6):
            x = _elu(self._linear(x, f"{prefix}.decoder.{layer}"))
        return self._linear(x, f"{prefix}.decoder.9")

    def _batch(self, user, movies, high, low):
        items = self._weights["tgt_model.iid_embedding.weight"][movies]
        gate = "dupgt.gating_mlp"
        blocks = []
        for key, values in (("H", high), ("L", low), ("U", user), ("I", items), ("D", high - low)):
            projected = self._linear(values, f"{gate}.proj.{key}.0")
            left, right = np.split(projected, 2, axis=-1)
            gated = left * _sigmoid(right)
            blocks.append(np.broadcast_to(gated, (len(movies), gated.shape[-1])))
        x = np.concatenate(blocks, axis=1)
        centered = x - x.mean(axis=1, keepdims=True)
        x = centered / np.sqrt((centered**2).mean(axis=1, keepdims=True) + np.float32(1e-5))
        x = x * self._weights[gate + ".norm.weight"] + self._weights[gate + ".norm.bias"]
        for layer in (0, 3, 6):
            x = _elu(self._linear(x, f"{gate}.net.{layer}"))
        alpha = _sigmoid(self._linear(x, gate + ".net.8"))
        d = self.embedding_dim
        bridge = (alpha * high + (1 - alpha) * low).reshape(-1, d, d)
        transferred = (user[None, None, :] @ bridge)[:, 0, :]
        return (transferred * items).sum(axis=1)

    def score(self, user_index: int, book_ratings, movie_indices) -> list[float]:
        """Return raw rating predictions in candidate order; do not clip to 1–5."""
        uid = _index(user_index, self.user_count, "source user index")
        positive, negative = [], []
        for book, rating in book_ratings:
            item = _index(book, self.item_count, "source book index")
            if isinstance(rating, bool) or not isinstance(rating, Integral) or not 1 <= rating <= 5:
                raise ValueError("A book rating must be an integer from 1 to 5.")
            (positive if rating >= 4 else negative).append(item)
        if not positive and not negative:
            raise ValueError("The original model requires a known source user's book history.")
        movies = [_index(i, self.item_count, "target movie index") for i in movie_indices]
        if not movies:
            return []
        high = self._branch(positive, "high")
        low = self._branch(negative, "low")
        user = self._weights["src_model.uid_embedding.weight"][uid]
        results = []
        for start in range(0, len(movies), 128):
            batch = self._batch(user, movies[start:start + 128], high, low)
            if not np.isfinite(batch).all():
                raise ValueError("The model produced a nonfinite rating.")
            results.extend(batch.tolist())
        return results
