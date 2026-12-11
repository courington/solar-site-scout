"""The agent's tools, as a FunctionToolset (SPEC.md, Agent and Tools).

Thin wrappers: each takes its Pydantic input model, calls the store or a pure module, and returns an output
model. A request the store can't answer becomes ModelRetry, whose message goes back to the model to act on.
This module never imports agent.py, so the tools can be tested on their own.
"""

from dataclasses import dataclass, field

import numpy as np
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from sitescout.geo import haversine_km
from sitescout.models import (
    AreaQuery,
    CellEvidence,
    CellIds,
    CellSetSummary,
    DevelopmentEvidence,
    DevelopmentFilter,
    DistanceQuery,
    DistanceResult,
    RankedCell,
    RankRequest,
    RankResult,
    RankTerm,
    SimilarCell,
    SimilarityEvidence,
    SimilarityQuery,
    SimilarityResult,
    Step,
    TerrainEvidence,
    TerrainFilter,
    VegetationEvidence,
    VegetationFilter,
    season_of,
)
from sitescout.ranking import TERM_FIELDS, score_cells
from sitescout.similarity import top_k_cells
from sitescout.store import CellSet, CellSets, Store, StoreError


@dataclass
class ScoutDeps:
    """Per-run dependencies: the shared store and this run's cell sets."""

    store: Store
    question: str = ""  # the user's question, for the validator's out-of-state check
    sets: CellSets = field(default_factory=CellSets)
    steps: list[Step] = field(default_factory=list)  # filled by agent.StepRecorder as tools run
    validator_retries: int = 0  # answers the output validator sent back
    validator_trimmed: list[str] = field(default_factory=list)  # candidates it removed after the retry
    # What rank_cells and describe_cells returned this run: the only cells an answer may name
    returned: dict[str, CellEvidence] = field(default_factory=dict)
    ranked_scores: dict[str, float] = field(default_factory=dict)
    ranked_terms: dict[str, dict[RankTerm, float]] = field(default_factory=dict)  # each score's terms


# Two retries per tool: enough for the model to fix a name or an id, not enough to loop.
scout_tools = FunctionToolset[ScoutDeps](max_retries=2)


def cell_set(ctx: RunContext[ScoutDeps], cell_set_id: str) -> CellSet:
    """The run's cell set by id, or a ModelRetry the model can act on."""
    try:
        return ctx.deps.sets.get(cell_set_id)
    except StoreError as e:
        raise ModelRetry(str(e)) from None


def summarize(s: CellSet, stats: dict[str, float], dropped_no_data: int = 0) -> CellSetSummary:
    return CellSetSummary(
        cell_set_id=s.cell_set_id,
        count=len(s.cell_ids),
        parent_id=s.parent_id,
        dropped_no_data=dropped_no_data,
        applied=s.applied,
        stats=stats,
    )


@scout_tools.tool
async def resolve_area(ctx: RunContext[ScoutDeps], q: AreaQuery) -> CellSetSummary:
    """Start a cell set from an area of Colorado: a preset region, a county, a lat/lon bounding box, or all of Colorado.

    kind='region' takes a preset name ('eastern Colorado', 'San Luis Valley', 'Western Slope') or a county name;
    kind='county' takes a Colorado county name; kind='bbox' takes bbox in degrees (cells whose center is inside);
    kind='colorado' takes nothing. Returns a cell_set_id to pass to the filters, the cell count, and the
    lat/lon extent of the cells' centers.
    """
    store = ctx.deps.store
    try:
        if q.kind == "colorado":
            ids, applied = store.all_cell_ids(), "all of Colorado"
        elif q.kind == "bbox":
            b = q.bbox
            if b is None:
                raise StoreError("kind='bbox' needs bbox with min_lon, min_lat, max_lon and max_lat.")
            if b.min_lon > b.max_lon or b.min_lat > b.max_lat:
                raise StoreError("bbox needs min_lon <= max_lon and min_lat <= max_lat.")
            ids = store.bbox_cell_ids(b.min_lon, b.min_lat, b.max_lon, b.max_lat)
            applied = f"cell centers within lon {b.min_lon}..{b.max_lon}, lat {b.min_lat}..{b.max_lat}"
        else:
            if not q.name or not q.name.strip():
                raise StoreError(f"kind={q.kind!r} needs a name, such as 'eastern Colorado' or 'Weld'.")
            region = store.region(q.name, county_only=q.kind == "county")
            ids = region["cell_ids"]
            applied = (
                f"{region['name']} County" if region["kind"] == "county" else f"{region['name']} ({region['rule']})"
            )
    except StoreError as e:
        raise ModelRetry(str(e)) from None
    s = ctx.deps.sets.add(ids, parent_id=None, applied=applied)
    return summarize(s, store.center_extent(s.cell_ids))


@scout_tools.tool
async def filter_terrain(ctx: RunContext[ScoutDeps], f: TerrainFilter) -> CellSetSummary:
    """Keep the cells in a set whose terrain meets the limits; returns a new cell set.

    max_slope_p90_deg: the 90th-percentile slope in degrees must be at or under this (default 5.0, the
    screening default for "flat"). min_flat_fraction: the share of the cell at or under 5 degrees, 0-1
    (default 0.6). min_south_fraction: optional share of the cell facing south (aspect 135-225 degrees,
    slope at least 2 degrees), 0-1. Flat cells have almost no such slopes, so with the flat limits any
    min_south_fraction leaves few or no cells: for flat south-facing land, rank with the south_facing weight
    instead. Cells without terrain data are dropped and counted in dropped_no_data.
    """
    parent = cell_set(ctx, f.cell_set_id)
    kept, no_data = ctx.deps.store.filter_terrain(
        parent.cell_ids, f.max_slope_p90_deg, f.min_flat_fraction, f.min_south_fraction
    )
    applied = f"slope_p90_deg <= {f.max_slope_p90_deg} and flat_fraction >= {f.min_flat_fraction}"
    if f.min_south_fraction is not None:
        applied += f" and south_fraction >= {f.min_south_fraction}"
    s = ctx.deps.sets.add(kept, parent_id=parent.cell_set_id, applied=applied)
    stats = ctx.deps.store.field_stats(s.cell_ids, ("slope_p90_deg", "flat_fraction"))
    return summarize(s, stats, dropped_no_data=no_data)


@scout_tools.tool
async def filter_vegetation(ctx: RunContext[ScoutDeps], f: VegetationFilter) -> CellSetSummary:
    """Keep the cells in a set with little dense vegetation; returns a new cell set.

    dense_veg_fraction is the share of a cell's clear Sentinel-2 pixels with NDVI at or above DENSE_VEG_NDVI.
    NDVI can't tell forest from irrigated fields or green pasture, so call it "dense vegetation", never
    "forest". max_dense_veg_fraction: keep cells at or under this share, 0-1 (default 0.2). Cells with no
    usable imagery are dropped and counted in dropped_no_data. stats.winter_imagery_cells counts kept cells
    whose only image is from December-February; stats.snow_risk_cells counts those plus mountain cells (2,700 m
    and up) imaged November-May. Snow hides vegetation, so mention snow risk when it's not 0.
    """
    parent = cell_set(ctx, f.cell_set_id)
    kept, no_data, winter, snow = ctx.deps.store.filter_vegetation(parent.cell_ids, f.max_dense_veg_fraction)
    s = ctx.deps.sets.add(
        kept, parent_id=parent.cell_set_id, applied=f"dense_veg_fraction <= {f.max_dense_veg_fraction}"
    )
    stats = ctx.deps.store.field_stats(s.cell_ids, ("dense_veg_fraction",)) | {
        "winter_imagery_cells": winter,
        "snow_risk_cells": snow,
    }
    return summarize(s, stats, dropped_no_data=no_data)


@scout_tools.tool
async def filter_development(ctx: RunContext[ScoutDeps], f: DevelopmentFilter) -> CellSetSummary:
    """Keep the cells in a set by their distance to development; returns a new cell set.

    Distance to development (dev_distance_km) is from a cell's center to the nearest lit 1 km block of VIIRS
    nighttime light, a proxy for towns, roads and industry, not for grid capacity. max_distance_km: keep cells
    at or under this many km. min_distance_km: optionally keep only cells at least this far (default 0).
    Cells without nighttime-light data are dropped and counted in dropped_no_data.
    """
    if f.min_distance_km > f.max_distance_km:
        raise ModelRetry(
            f"min_distance_km ({f.min_distance_km}) is above max_distance_km ({f.max_distance_km}); "
            "give a min at or under the max."
        )
    parent = cell_set(ctx, f.cell_set_id)
    kept, no_data = ctx.deps.store.filter_development(parent.cell_ids, f.max_distance_km, f.min_distance_km)
    applied = f"dev_distance_km <= {f.max_distance_km}"
    if f.min_distance_km > 0:
        applied += f" and dev_distance_km >= {f.min_distance_km}"
    s = ctx.deps.sets.add(kept, parent_id=parent.cell_set_id, applied=applied)
    return summarize(s, ctx.deps.store.field_stats(s.cell_ids, ("dev_distance_km",)), dropped_no_data=no_data)


@scout_tools.tool
async def measure_distance(ctx: RunContext[ScoutDeps], q: DistanceQuery) -> DistanceResult:
    """Great-circle distance in km from a cell's center to another cell's center or to a lat/lon point.

    to_point is (lon, lat) in degrees, inside Colorado.
    """
    store = ctx.deps.store
    try:
        lat1, lon1 = store.cell_center(q.from_cell)
        if q.to_cell is not None:
            lat2, lon2 = store.cell_center(q.to_cell)
            to = q.to_cell
        else:
            lon2, lat2 = q.to_point
            to = f"{lat2:.4f}, {lon2:.4f}"
    except StoreError as e:
        raise ModelRetry(str(e)) from None
    return DistanceResult(from_cell=q.from_cell, to=to, distance_km=round(haversine_km(lat1, lon1, lat2, lon2), 2))


@scout_tools.tool
async def find_similar(ctx: RunContext[ScoutDeps], q: SimilarityQuery) -> SimilarityResult:
    """Find the cells in a set whose Sentinel-2 imagery looks most like a reference; returns a new cell set.

    Give exactly one reference: reference_site (the name of a known operating solar plant), reference_cell
    (a cell_id), or reference_point ((lon, lat) in degrees, inside one of Colorado's cells). An unknown site
    name gets the list of known ones. Each cell is about 9 overlapping 3.8 km image fragments; a cell scores its best
    fragment's cosine similarity (-1..1) of SigLIP image embeddings to the reference fragment. That's visual
    likeness of the whole window, so it follows the landscape (terrain, land cover, field patterns), not one
    feature: a solar plant reference finds land like the plant's surroundings, not other solar plants. It
    says nothing about whether the land could host solar. Scores bunch between about 0.9 and 1.0, so compare them with each other, not
    with a fixed bar. About 8% of Colorado's cells have no usable embeddings and are never returned.
    top_k: how many cells to keep, 1-50. The new set carries the scores, so rank_cells can use a similarity
    term on it and on any set filtered from it.
    """
    parent = cell_set(ctx, q.cell_set_id)
    store = ctx.deps.store
    try:
        emb = store.embeddings()
        if q.reference_site is not None:
            row, reference = store.site_reference_row(q.reference_site)
        elif q.reference_cell is not None:
            row, reference = store.cell_reference_row(q.reference_cell), q.reference_cell
        else:
            lon, lat = q.reference_point
            row, reference = store.point_reference_row(lat, lon), f"{lat:.4f}, {lon:.4f}"
    except StoreError as e:
        raise ModelRetry(str(e)) from None

    allowed = set(parent.cell_ids)
    best = top_k_cells(emb.matrix, emb.matrix[row], emb.cell_ids, allowed=allowed, k=q.top_k)
    cells = [
        SimilarCell(
            cell_id=cell,
            score=round(score, 4),
            fragment_id=str(emb.fragment_ids[r]),
            fragment_imagery_date=str(emb.imagery_dates[r]),
        )
        for cell, r, score in best
    ]
    s = ctx.deps.sets.add(
        [c.cell_id for c in cells],
        parent_id=parent.cell_set_id,
        applied=f"top {q.top_k} by similarity to {reference}",
        similarity={c.cell_id: (c.score, c.fragment_id) for c in cells},
        similarity_reference=reference,
    )
    return SimilarityResult(
        cell_set_id=s.cell_set_id,
        reference=reference,
        reference_fragment_id=str(emb.fragment_ids[row]),
        reference_imagery_date=str(emb.imagery_dates[row]),
        searched=int(np.isin(emb.cell_ids, list(allowed)).sum()),
        cells=cells,
    )


def evidence(store: Store, row: dict, similarity: tuple[float, str] | None, reference: str | None) -> CellEvidence:
    """A cell's evidence from its store row, plus its similarity when the cell set carries one."""
    sim = None
    if similarity is not None and reference is not None:
        score, fragment_id = similarity
        date = store.fragment_imagery_date(fragment_id)
        sim = SimilarityEvidence(
            reference=reference,
            score=score,
            fragment_id=fragment_id,
            fragment_imagery_date=date,
            fragment_imagery_season=season_of(date),
        )
    return CellEvidence(
        cell_id=row["cell_id"],
        lat=row["lat"],
        lon=row["lon"],
        county=row["county"],
        terrain=TerrainEvidence(**{k: row[k] for k in TerrainEvidence.model_fields}),
        development=DevelopmentEvidence(**{k: row[k] for k in DevelopmentEvidence.model_fields}),
        vegetation=VegetationEvidence(**{k: row[k] for k in VegetationEvidence.model_fields}),
        similarity=sim,
    )


@scout_tools.tool
async def rank_cells(ctx: RunContext[ScoutDeps], r: RankRequest) -> RankResult:
    """Score and order the cells in a set; returns the best (at most 10) with their full evidence.

    weights: 0-1 per term, at least one above 0. Terms: flatness (flat_fraction), low_vegetation (low
    dense_veg_fraction), near_development (short dev_distance_km), south_facing (south_fraction), and
    similarity (the find_similar score; only on a set from find_similar or filtered from one). Each term is
    scaled 0-1 across the set's cells, so it ranks cells against each other; a cell missing a value scores 0
    on that term. The score is the weighted mean of the terms, 0-1, and is not a probability: report it with
    its terms. Equal scores go in cell_id order. limit: how many cells to return, 1-10.
    """
    s = cell_set(ctx, r.cell_set_id)
    if r.weights.get("similarity", 0) > 0 and s.similarity is None:
        raise ModelRetry(
            f"The similarity term needs a cell set from find_similar, or one filtered from it; {s.cell_set_id} "
            "isn't. Call find_similar on this set first, or rank without a similarity weight."
        )
    store = ctx.deps.store
    rows = store.cell_rows(s.cell_ids)
    ids = list(rows)
    sims = s.similarity or {}
    raw = {
        term: [sims[c][0] if c in sims else None for c in ids]
        if field_name == "similarity"
        else [rows[c][field_name] for c in ids]
        for term, (field_name, _) in TERM_FIELDS.items()
        if r.weights.get(term, 0) > 0
    }
    ranked = score_cells(ids, raw, r.weights)[: r.limit]
    cells = [
        RankedCell(
            rank=i,
            score=score,
            terms=terms,
            evidence=evidence(store, rows[c], sims.get(c), s.similarity_reference),
        )
        for i, (c, score, terms) in enumerate(ranked, start=1)
    ]
    for c in cells:
        ctx.deps.returned[c.evidence.cell_id] = c.evidence
        ctx.deps.ranked_scores[c.evidence.cell_id] = c.score
        ctx.deps.ranked_terms[c.evidence.cell_id] = c.terms
    return RankResult(cell_set_id=s.cell_set_id, ranked_from=len(ids), cells=cells)


@scout_tools.tool
async def describe_cells(ctx: RunContext[ScoutDeps], q: CellIds) -> list[CellEvidence]:
    """The full evidence for up to 10 cells by cell_id: terrain, distance to development, vegetation.

    Use cell_ids returned by rank_cells or find_similar. Similarity scores aren't included; rank a find_similar
    set to see them.
    """
    ids = list(dict.fromkeys(q.cell_ids))
    rows = ctx.deps.store.cell_rows(ids)
    unknown = [c for c in ids if c not in rows]
    if unknown:
        raise ModelRetry(f"No Colorado cell {', '.join(unknown)}. Use cell_ids returned by rank_cells or find_similar.")
    described = [evidence(ctx.deps.store, rows[c], None, None) for c in ids]
    for e in described:
        ctx.deps.returned.setdefault(e.cell_id, e)  # keep rank_cells' copy, which may carry similarity
    return described
