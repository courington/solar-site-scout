"""ranking.py: 0-1 term scaling across the ranked cells, a weighted score, ties on cell_id."""

import pytest

from sitescout.ranking import TERM_FIELDS, scale, score_cells


def test_scale_maps_the_lowest_to_0_and_the_highest_to_1() -> None:
    assert scale([0.2, 0.6, 1.0]) == pytest.approx([0.0, 0.5, 1.0])


def test_scale_can_reward_low_values() -> None:
    assert scale([0.0, 5.0, 10.0], higher_is_better=False) == pytest.approx([1.0, 0.5, 0.0])


def test_a_missing_value_scores_0_and_does_not_stretch_the_range() -> None:
    assert scale([0.5, None, 1.0]) == pytest.approx([0.0, 0.0, 1.0])


def test_equal_values_all_score_1() -> None:
    # No cell is worse than another on this term
    assert scale([0.7, 0.7]) == [1.0, 1.0]
    assert scale([0.7]) == [1.0]


def test_all_missing_scores_0_and_no_cells_is_empty() -> None:
    assert scale([None, None]) == [0.0, 0.0]
    assert scale([]) == []


def test_terms_read_the_store_fields_the_spec_names() -> None:
    assert TERM_FIELDS == {
        "flatness": ("flat_fraction", True),
        "low_vegetation": ("dense_veg_fraction", False),
        "near_development": ("dev_distance_km", False),
        "south_facing": ("south_fraction", True),
        "similarity": ("similarity", True),
    }


def test_flatness_alone_orders_by_flat_fraction_with_ties_on_cell_id() -> None:
    cells = ["c", "a", "d", "b"]
    raw = {"flatness": [0.9, 0.5, 0.9, 1.0]}
    ranked = score_cells(cells, raw, {"flatness": 1.0})
    assert [c for c, _, _ in ranked] == ["b", "c", "d", "a"]
    assert [s for _, s, _ in ranked] == [1.0, 0.8, 0.8, 0.0]


def test_score_is_the_weighted_mean_of_the_terms() -> None:
    raw = {"flatness": [1.0, 0.0], "near_development": [10.0, 0.0]}
    ranked = dict((c, (s, t)) for c, s, t in score_cells(["x", "y"], raw, {"flatness": 1.0, "near_development": 0.5}))
    # x: flatness 1, near_development 0 (farthest) -> (1*1 + 0.5*0) / 1.5
    assert ranked["x"] == (pytest.approx(0.6667), {"flatness": 1.0, "near_development": 0.0})
    assert ranked["y"] == (pytest.approx(0.3333), {"flatness": 0.0, "near_development": 1.0})


def test_terms_with_zero_weight_are_left_out() -> None:
    raw = {"flatness": [1.0, 0.0], "south_facing": [0.0, 1.0]}
    ranked = score_cells(["x", "y"], raw, {"flatness": 1.0, "south_facing": 0.0})
    assert [c for c, _, _ in ranked] == ["x", "y"]
    assert all(set(t) == {"flatness"} for _, _, t in ranked)


def test_scores_and_terms_are_rounded_to_4_decimals_and_within_0_1() -> None:
    raw = {"flatness": [0.1, 0.4, 0.8], "low_vegetation": [0.3, None, 0.05]}
    for _, s, terms in score_cells(["a", "b", "c"], raw, {"flatness": 0.3, "low_vegetation": 0.7}):
        assert 0 <= s <= 1 and s == round(s, 4)
        assert all(0 <= v <= 1 and v == round(v, 4) for v in terms.values())


def test_no_cells_ranks_nothing() -> None:
    assert score_cells([], {"flatness": []}, {"flatness": 1.0}) == []
