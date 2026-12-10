"""The agent's tools, as a FunctionToolset (SPEC.md, Agent and Tools).

Thin wrappers: each takes its Pydantic input model, calls the store or a pure module, and returns an output
model. A request the store can't answer becomes ModelRetry, whose message goes back to the model to act on.
This module never imports agent.py, so the tools can be tested on their own.
"""

from dataclasses import dataclass, field

from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset

from sitescout.models import AreaQuery, CellSetSummary
from sitescout.store import CellSet, CellSets, Store, StoreError


@dataclass
class ScoutDeps:
    """Per-run dependencies: the shared store and this run's cell sets."""

    store: Store
    sets: CellSets = field(default_factory=CellSets)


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
