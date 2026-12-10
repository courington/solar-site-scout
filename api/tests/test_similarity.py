"""sitescout/similarity.py: L2 normalization and cosine top-k by cell, over a plain numpy matrix."""

import numpy as np
import pytest

from sitescout.similarity import normalize, top_k_cells

CELLS = np.array(["a", "a", "b", "b", "c", "c"])


def matrix(seed: int = 0) -> np.ndarray:
    return normalize(np.random.default_rng(seed).normal(size=(6, 16)).astype(np.float32))


def test_normalize_gives_unit_rows_and_leaves_zero_rows_alone() -> None:
    m = normalize(np.array([[3.0, 4.0], [0.0, 0.0]], dtype=np.float32))
    assert m[0].tolist() == pytest.approx([0.6, 0.8])
    assert m[1].tolist() == [0.0, 0.0]
    assert m.dtype == np.float32


def test_a_fragments_own_cell_ranks_first() -> None:
    m = matrix()
    for row in range(len(CELLS)):
        best = top_k_cells(m, m[row], CELLS, allowed=None, k=3)
        assert best[0][0] == CELLS[row]
        assert best[0][1] == row
        assert best[0][2] == pytest.approx(1.0, abs=1e-5)


def test_a_cell_scores_its_best_fragment() -> None:
    m = normalize(np.array([[1, 0], [0, 1], [0.6, 0.8], [1, 1], [-1, 0], [0, -1]], dtype=np.float32))
    best = top_k_cells(m, np.array([1.0, 0.0], dtype=np.float32), CELLS, allowed=None, k=3)
    assert [(c, r) for c, r, _ in best] == [("a", 0), ("b", 3), ("c", 5)]
    assert [s for *_, s in best] == pytest.approx([1.0, 2**-0.5, 0.0], abs=1e-6)


def test_top_k_respects_the_allowed_cells() -> None:
    m = matrix()
    best = top_k_cells(m, m[0], CELLS, allowed={"b", "c"}, k=5)
    assert {c for c, *_ in best} == {"b", "c"}
    assert all(CELLS[r] in {"b", "c"} for _, r, _ in best)


def test_top_k_cuts_and_breaks_ties_on_cell_id() -> None:
    m = np.ones((6, 2), dtype=np.float32) / np.sqrt(2)
    best = top_k_cells(m, m[0], np.array(["c", "c", "a", "a", "b", "b"]), allowed=None, k=2)
    assert [c for c, *_ in best] == ["a", "b"]


def test_nothing_allowed_gives_nothing() -> None:
    m = matrix()
    assert top_k_cells(m, m[0], CELLS, allowed=set(), k=3) == []
