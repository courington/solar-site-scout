"""Every Pydantic model at a tool boundary or in the agent's answer (SPEC.md, Agent and Tools).

This module mirrors the spec's "Core models" block; tests/test_models.py fails if the two
drift apart. Change the spec first, then this file.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, model_validator

from sitescout.thresholds import CO_MAX_LAT, CO_MAX_LON, CO_MIN_LAT, CO_MIN_LON

CellId = Annotated[str, Field(pattern=r"^\d+[UD]_\d+[LR]$")]  # normalized form; confirmed in Task 1
Season = Literal["winter", "spring", "summer", "autumn"]  # meteorological: Dec-Feb is winter

# Every answer's caveats include this line (SPEC.md, Agent and Tools: output validator)
SCREENING_CAVEAT = "Screening only: not an engineering, permitting or interconnection assessment."
SEASON_OF_MONTH: dict[int, Season] = {
    **dict.fromkeys((12, 1, 2), "winter"),
    **dict.fromkeys((3, 4, 5), "spring"),
    **dict.fromkeys((6, 7, 8), "summer"),
    **dict.fromkeys((9, 10, 11), "autumn"),
}


def season_of(iso_date: str) -> Season:
    """Meteorological season of an ISO date ('YYYY-MM-DD')."""
    return SEASON_OF_MONTH[int(iso_date[5:7])]


Lat = Annotated[float, Field(ge=CO_MIN_LAT, le=CO_MAX_LAT)]  # V1 is Colorado only
Lon = Annotated[float, Field(ge=CO_MIN_LON, le=CO_MAX_LON)]


class BBox(BaseModel):
    min_lon: Lon
    min_lat: Lat
    max_lon: Lon
    max_lat: Lat


class AreaQuery(BaseModel):
    kind: Literal["region", "county", "bbox", "colorado"]
    name: str | None = None  # region or county name, matched against regions.json
    bbox: BBox | None = None


class CellSetSummary(BaseModel):
    cell_set_id: str
    count: int
    parent_id: str | None  # the set this one was filtered from
    dropped_no_data: int = 0
    applied: str  # e.g. "slope_p90_deg <= 5.0 and flat_fraction >= 0.6"
    stats: dict[str, float]  # min/median/max of the filtered field, for the agent's reasoning


class TerrainFilter(BaseModel):
    cell_set_id: str
    max_slope_p90_deg: float = Field(5.0, gt=0, le=45)
    min_flat_fraction: float = Field(0.6, ge=0, le=1)
    min_south_fraction: float | None = Field(None, ge=0, le=1)


class VegetationFilter(BaseModel):
    cell_set_id: str
    max_dense_veg_fraction: float = Field(0.2, ge=0, le=1)


class DevelopmentFilter(BaseModel):
    cell_set_id: str
    max_distance_km: float = Field(gt=0, le=100)
    min_distance_km: float = Field(0, ge=0)


class SimilarityQuery(BaseModel):
    cell_set_id: str
    reference_site: str | None = None  # a name in reference_sites.json
    reference_cell: CellId | None = None
    reference_point: tuple[Lon, Lat] | None = None
    top_k: int = Field(10, ge=1, le=50)

    @model_validator(mode="after")
    def one_reference(self) -> "SimilarityQuery":
        given = [r for r in (self.reference_site, self.reference_cell, self.reference_point) if r is not None]
        if len(given) != 1:
            raise ValueError("give exactly one of reference_site, reference_cell or reference_point")
        return self


class SimilarCell(BaseModel):
    cell_id: CellId
    score: float  # cosine, -1..1, of the cell's best fragment
    fragment_id: str
    fragment_imagery_date: str


class SimilarityResult(BaseModel):
    cell_set_id: str  # a new set holding the top_k cells, so rank_cells can use it
    reference: str  # the site name, cell id or "lat, lon" that was searched for
    reference_fragment_id: str
    reference_imagery_date: str
    searched: int  # fragments scored
    cells: list[SimilarCell]  # best first, at most top_k


class DistanceQuery(BaseModel):
    from_cell: CellId
    to_cell: CellId | None = None
    to_point: tuple[Lon, Lat] | None = None

    @model_validator(mode="after")
    def one_target(self) -> "DistanceQuery":
        if (self.to_cell is None) == (self.to_point is None):
            raise ValueError("give exactly one of to_cell or to_point")
        return self


class DistanceResult(BaseModel):
    from_cell: CellId
    to: str  # the cell id or "lat, lon"
    distance_km: float  # haversine between cell centers (or center and point)


class CellIds(BaseModel):
    cell_ids: list[CellId] = Field(min_length=1, max_length=10)


# A value is None where the cell has no data for it (the cell's terrain or VIIRS patch was unusable).
class TerrainEvidence(BaseModel):
    slope_mean_deg: float | None
    slope_p90_deg: float | None
    flat_fraction: float | None
    south_fraction: float | None
    elevation_mean_m: float | None


class DevelopmentEvidence(BaseModel):
    dev_distance_km: float | None
    radiance_mean: float | None  # nW/cm²/sr, VIIRS annual median for viirs_year
    lit_fraction: float | None
    viirs_year: int  # 2016-2023; each cell has one year (Task 1)


class VegetationEvidence(BaseModel):
    ndvi_median: float | None
    dense_veg_fraction: float | None
    clear_fraction: float
    imagery_date: str  # ISO date of the Sentinel-2 acquisition
    imagery_season: Season  # 24% of Colorado's images are winter (Task 1)
    snow_risk: bool  # winter imagery, or November-May imagery at or above 2,700 m (Task 10)


class SimilarityEvidence(BaseModel):
    reference: str
    score: float  # cosine, -1..1
    fragment_id: str
    fragment_imagery_date: str
    fragment_imagery_season: Season


class CellEvidence(BaseModel):
    cell_id: CellId
    lat: float
    lon: float
    county: str | None
    terrain: TerrainEvidence
    development: DevelopmentEvidence
    vegetation: VegetationEvidence
    similarity: SimilarityEvidence | None = None


RankTerm = Literal["flatness", "low_vegetation", "near_development", "south_facing", "similarity"]


class RankRequest(BaseModel):
    cell_set_id: str
    weights: dict[RankTerm, Annotated[float, Field(ge=0, le=1)]]
    limit: int = Field(10, ge=1, le=10)

    @model_validator(mode="after")
    def some_weight(self) -> "RankRequest":
        if not any(w > 0 for w in self.weights.values()):
            raise ValueError("at least one weight must be above 0")
        return self


class RankedCell(BaseModel):
    rank: int
    score: float
    terms: dict[RankTerm, float]  # each term's 0-1 value before weighting
    evidence: CellEvidence


class RankResult(BaseModel):
    cell_set_id: str
    ranked_from: int  # how many cells were scored
    cells: list[RankedCell]


# The agent's output type: what the model writes. It names cells; it never copies their numbers.


class Interpretation(BaseModel):
    area: str  # e.g. "eastern Colorado preset (19 counties)"
    constraints: list[str]  # e.g. ["slope p90 <= 5.0°", "dev distance <= 10 km"]
    not_evaluated: list[str]  # e.g. ["grid interconnection capacity: not in V1 data"]


class CandidatePick(BaseModel):
    cell_id: CellId  # a cell rank_cells or describe_cells returned in this run
    reasoning: str = Field(max_length=400)  # the model's words; numbers in it must match evidence


class AgentAnswer(BaseModel):
    interpretation: Interpretation
    candidates: list[CandidatePick] = Field(max_length=10)
    summary: str = Field(max_length=600)
    caveats: list[str]  # always includes the screening-only caveat


# The run's answer: the server attaches each pick's rank, score and evidence from the tools' results


class Candidate(BaseModel):
    rank: int  # 1 = best; by rank score, then cell_id
    cell_id: CellId
    score: float | None  # the rank_cells score; None for a cell only describe_cells returned
    terms: dict[RankTerm, float] = {}  # the score's 0-1 terms from rank_cells; empty when there's no score
    reasoning: str = Field(max_length=400)
    evidence: CellEvidence


class SiteScoutAnswer(BaseModel):
    interpretation: Interpretation
    candidates: list[Candidate] = Field(max_length=10)
    summary: str = Field(max_length=600)
    caveats: list[str]  # always includes the screening-only caveat


# What a run adds around the answer; Task 19's ScoutResponse wraps them


class Step(BaseModel):
    tool: str
    input: dict[str, Any]  # the tool's arguments as the model sent them
    result_count: int | None  # cells in the new set or cells returned; None for a retried call or a distance
    ms: int
    error: str | None = None  # the retry message the model got back, if the call failed


class Usage(BaseModel):
    model: str
    requests: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None  # None when the model has no published price
    latency_ms: int
