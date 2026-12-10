"""Rank score (SPEC.md, Definitions): pure functions, no I/O.

Each term is one store field scaled 0-1 across the cells being ranked (min-max, flipped where low is good).
A cell's score is the weighted mean of its terms, so it is 0-1 as well. It orders cells against each other;
it is not a probability. Scores are rounded to 4 decimals, and cells with equal scores go in cell_id order.
"""

from collections.abc import Mapping, Sequence

# term -> (the store field it reads, whether a higher value is better)
TERM_FIELDS: dict[str, tuple[str, bool]] = {
    "flatness": ("flat_fraction", True),
    "low_vegetation": ("dense_veg_fraction", False),
    "near_development": ("dev_distance_km", False),
    "south_facing": ("south_fraction", True),
    "similarity": ("similarity", True),  # the cosine score a find_similar set carries
}


def scale(values: Sequence[float | None], higher_is_better: bool = True) -> list[float]:
    """Min-max scale to 0-1 across the cells. A missing value scores 0; when every value is equal, all score 1."""
    present = [v for v in values if v is not None]
    if not present:
        return [0.0] * len(values)
    lo, hi = min(present), max(present)
    if hi == lo:
        return [0.0 if v is None else 1.0 for v in values]
    out = []
    for v in values:
        if v is None:
            out.append(0.0)
        else:
            t = (v - lo) / (hi - lo)
            out.append(t if higher_is_better else 1.0 - t)
    return out


def score_cells(
    cell_ids: Sequence[str], raw: Mapping[str, Sequence[float | None]], weights: Mapping[str, float]
) -> list[tuple[str, float, dict[str, float]]]:
    """(cell_id, score, {term: 0-1 value}) best first. raw[term][i] is cell_ids[i]'s field value for the term.

    Only terms with a weight above 0 count, and only they appear in the terms.
    """
    used = {t: w for t, w in weights.items() if w > 0}
    total = sum(used.values())
    terms = {t: scale(raw[t], TERM_FIELDS[t][1]) for t in used}
    ranked = []
    for i, cell in enumerate(cell_ids):
        values = {t: round(terms[t][i], 4) for t in used}
        score = round(sum(used[t] * terms[t][i] for t in used) / total, 4)
        ranked.append((cell, score, values))
    return sorted(ranked, key=lambda r: (-r[1], r[0]))
