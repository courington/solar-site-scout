"""The core Pydantic models (SPEC.md, Agent and Tools): limits, validators, and agreement with the spec."""

import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from sitescout import models
from sitescout.models import (
    BBox,
    Candidate,
    CellEvidence,
    CellIds,
    DevelopmentEvidence,
    DistanceQuery,
    Interpretation,
    RankRequest,
    SimilarityQuery,
    SiteScoutAnswer,
    TerrainEvidence,
    VegetationEvidence,
)

SPEC = Path(__file__).resolve().parents[2] / "SPEC.md"

# ---------------------------------------------------------------- agreement with SPEC.md


def spec_models() -> dict[str, type[BaseModel]]:
    """Execute the spec's "Core models" code block and return its models by name."""
    text = SPEC.read_text()
    block = re.search(r"\*\*Core models\*\*.*?```python\n(.*?)```", text, re.S)
    assert block, "SPEC.md has no Core models code block"
    namespace: dict[str, Any] = {}
    exec(block.group(1), namespace)
    return {
        k: v for k, v in namespace.items() if isinstance(v, type) and issubclass(v, BaseModel) and v is not BaseModel
    }


def without_descriptions(schema: Any) -> Any:
    """Docstrings become JSON-schema descriptions; they may differ from the spec, fields and limits may not."""
    if isinstance(schema, dict):
        return {k: without_descriptions(v) for k, v in schema.items() if k != "description"}
    if isinstance(schema, list):
        return [without_descriptions(v) for v in schema]
    return schema


def test_every_spec_model_exists_in_models_py() -> None:
    missing = sorted(set(spec_models()) - set(vars(models)))
    assert not missing, f"in SPEC.md but not models.py: {missing}"


@pytest.mark.parametrize("name", sorted(spec_models()))
def test_model_schema_matches_spec(name: str) -> None:
    ours = getattr(models, name)
    theirs = spec_models()[name]
    assert without_descriptions(ours.model_json_schema()) == without_descriptions(theirs.model_json_schema())


# ---------------------------------------------------------------- ids and Colorado bounds


def test_cell_id_accepts_normalized_form() -> None:
    assert CellIds(cell_ids=["436U_896L"]).cell_ids == ["436U_896L"]


@pytest.mark.parametrize("bad", ["MT10_436U_896L", "436U896L", "436X_896L", ""])
def test_cell_id_rejects_other_forms(bad: str) -> None:
    with pytest.raises(ValidationError):
        CellIds(cell_ids=[bad])


def test_point_outside_colorado_is_rejected() -> None:
    cheyenne = (-104.82, 41.14)
    with pytest.raises(ValidationError, match="less than or equal to 41"):
        SimilarityQuery(cell_set_id="s1", reference_point=cheyenne)


def test_bbox_outside_colorado_is_rejected() -> None:
    with pytest.raises(ValidationError):
        BBox(min_lon=-110.0, min_lat=38.0, max_lon=-105.0, max_lat=39.0)


# ---------------------------------------------------------------- validators


def test_similarity_needs_a_reference() -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        SimilarityQuery(cell_set_id="s1")


def test_similarity_rejects_two_references() -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        SimilarityQuery(cell_set_id="s1", reference_site="Comanche Solar", reference_cell="436U_896L")


def test_similarity_accepts_one_reference() -> None:
    q = SimilarityQuery(cell_set_id="s1", reference_cell="436U_896L")
    assert q.top_k == 10


def test_distance_needs_a_target() -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        DistanceQuery(from_cell="436U_896L")


def test_distance_rejects_two_targets() -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        DistanceQuery(from_cell="436U_896L", to_cell="437U_896L", to_point=(-104.0, 39.0))


def test_rank_rejects_all_zero_weights() -> None:
    with pytest.raises(ValidationError, match="at least one weight"):
        RankRequest(cell_set_id="s1", weights={"flatness": 0.0, "near_development": 0.0})


def test_rank_rejects_unknown_term() -> None:
    with pytest.raises(ValidationError):
        RankRequest(cell_set_id="s1", weights={"irradiance": 1.0})


def test_rank_limit_is_capped_at_ten() -> None:
    with pytest.raises(ValidationError):
        RankRequest(cell_set_id="s1", weights={"flatness": 1.0}, limit=11)


def test_describe_cells_caps_at_ten() -> None:
    with pytest.raises(ValidationError):
        CellIds(cell_ids=[f"{400 + i}U_896L" for i in range(11)])


# ---------------------------------------------------------------- evidence and the answer


def evidence(**vegetation: Any) -> CellEvidence:
    return CellEvidence(
        cell_id="436U_896L",
        lat=39.27,
        lon=-103.70,
        county="Lincoln",
        terrain=TerrainEvidence(
            slope_mean_deg=1.1, slope_p90_deg=1.9, flat_fraction=0.94, south_fraction=0.21, elevation_mean_m=1692.0
        ),
        development=DevelopmentEvidence(dev_distance_km=3.2, radiance_mean=0.6, lit_fraction=0.02, viirs_year=2019),
        vegetation=VegetationEvidence(
            **{
                "ndvi_median": 0.36,
                "dense_veg_fraction": 0.04,
                "clear_fraction": 1.0,
                "imagery_date": "2019-06-03",
                "imagery_season": "summer",
                "snow_risk": False,
            }
            | vegetation
        ),
    )


def test_vegetation_allows_null_values_for_no_data() -> None:
    e = evidence(ndvi_median=None, dense_veg_fraction=None, clear_fraction=0.2)
    assert e.vegetation.ndvi_median is None


def test_vegetation_needs_its_snow_risk_flag() -> None:
    with pytest.raises(ValidationError):
        VegetationEvidence(
            ndvi_median=0.1,
            dense_veg_fraction=0.0,
            clear_fraction=1.0,
            imagery_date="2021-04-20",
            imagery_season="spring",
        )


def test_vegetation_rejects_unknown_season() -> None:
    with pytest.raises(ValidationError):
        evidence(imagery_season="monsoon")


def test_reasoning_is_capped_at_400_characters() -> None:
    with pytest.raises(ValidationError):
        Candidate(rank=1, cell_id="436U_896L", score=0.9, reasoning="x" * 401, evidence=evidence())


def test_answer_holds_at_most_ten_candidates() -> None:
    candidate = Candidate(rank=1, cell_id="436U_896L", score=0.9, reasoning="Flat.", evidence=evidence())
    interpretation = Interpretation(area="Lincoln County", constraints=[], not_evaluated=[])
    with pytest.raises(ValidationError):
        SiteScoutAnswer(
            interpretation=interpretation, candidates=[candidate] * 11, summary="s", caveats=["Screening only."]
        )
