"""Cosine similarity over L2-normalized SigLIP embeddings, scored per fragment and reported per cell.

Pure: no I/O (SPEC.md Boundaries). The matrix is a plain numpy array, about 24,000 x 1,152 float32
(SPEC.md Decisions, 4: numpy in memory over DuckDB vss).
"""

from collections.abc import Collection

import numpy as np


def normalize(matrix: np.ndarray) -> np.ndarray:
    """Rows scaled to unit length, as float32; an all-zero row stays zero."""
    m = np.asarray(matrix, dtype=np.float32)
    norms = np.linalg.norm(m, axis=-1, keepdims=True)
    return np.divide(m, norms, out=np.zeros_like(m), where=norms > 0)


def top_k_cells(
    matrix: np.ndarray,
    reference: np.ndarray,
    fragment_cells: np.ndarray,
    allowed: Collection[str] | None,
    k: int,
) -> list[tuple[str, int, float]]:
    """The k cells whose best fragment is most similar to the reference: (cell_id, row, cosine), best first.

    matrix and reference are L2-normalized, so the dot product is the cosine. fragment_cells gives each row's
    cell. Only cells in allowed are scored (None: every cell). Ties break on cell_id.
    """
    rows = np.arange(len(fragment_cells))
    if allowed is not None:
        rows = rows[np.isin(fragment_cells, list(allowed))]
    if rows.size == 0:
        return []
    scores = matrix[rows] @ np.asarray(reference, dtype=np.float32)
    best: dict[str, tuple[int, float]] = {}
    for row, score in zip(rows.tolist(), scores.tolist(), strict=True):
        cell = str(fragment_cells[row])
        if cell not in best or score > best[cell][1]:
            best[cell] = (row, score)
    ranked = sorted(best.items(), key=lambda item: (-item[1][1], item[0]))[:k]
    return [(cell, row, score) for cell, (row, score) in ranked]
