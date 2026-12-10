"""The agent's tools on the synthetic 20-cell fixture store (tests/fixtures/store/).

Fixture layout: five cells per county in a west-to-east row at one latitude.
  Alamosa 37.55 N, lon -106.05..-105.57   Lincoln 39.20 N, lon -103.95..-103.47
  Mesa    39.05 N, lon -108.75..-108.27   Weld    40.45 N, lon -104.75..-104.27
Presets: eastern Colorado = Lincoln + Weld, San Luis Valley = Alamosa, Western Slope = Mesa.
Terrain values are in build_fixture_store.TERRAIN; cell ids count westward, so a row's west-most cell has the
largest L number.
"""

from types import SimpleNamespace

import pytest
from pydantic_ai import Agent, ModelRetry
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    RetryPromptPart,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

from sitescout.geo import haversine_km
from sitescout.models import (
    AreaQuery,
    BBox,
    CellIds,
    DevelopmentFilter,
    DistanceQuery,
    RankRequest,
    SimilarityQuery,
    TerrainFilter,
    VegetationFilter,
)
from sitescout.store import CellSets, Store
from sitescout.tools import (
    ScoutDeps,
    cell_set,
    describe_cells,
    filter_development,
    filter_terrain,
    filter_vegetation,
    find_similar,
    measure_distance,
    rank_cells,
    resolve_area,
    scout_tools,
)
from tests.fixtures.build_fixture_store import STORE_DIR

pytestmark = pytest.mark.anyio

ALAMOSA = ["416U_919L", "416U_920L", "416U_921L", "416U_922L", "416U_923L"]
LINCOLN = ["436U_892L", "436U_893L", "436U_894L", "436U_895L", "436U_896L"]
WELD = ["450U_898L", "450U_899L", "450U_900L", "450U_901L", "450U_902L"]
MESA = ["432U_936L", "432U_937L", "432U_938L", "432U_939L", "432U_940L"]


@pytest.fixture(scope="module")
def store() -> Store:
    return Store(STORE_DIR)


@pytest.fixture
def deps(store: Store) -> ScoutDeps:
    return ScoutDeps(store=store, sets=CellSets())


def ctx(deps: ScoutDeps) -> SimpleNamespace:
    """The tools only read ctx.deps, so a bare stand-in for RunContext is enough."""
    return SimpleNamespace(deps=deps)


async def resolve(deps: ScoutDeps, **query):
    return await resolve_area(ctx(deps), AreaQuery(**query))


# ---------------------------------------------------------------- resolve_area


async def test_region_preset(deps: ScoutDeps) -> None:
    summary = await resolve(deps, kind="region", name="eastern Colorado")
    assert summary.count == 10
    assert summary.parent_id is None
    assert "eastern Colorado" in summary.applied
    assert sorted(deps.sets.get(summary.cell_set_id).cell_ids) == LINCOLN + WELD


async def test_county(deps: ScoutDeps) -> None:
    summary = await resolve(deps, kind="county", name="Alamosa")
    assert summary.count == 5
    assert list(deps.sets.get(summary.cell_set_id).cell_ids) == ALAMOSA


@pytest.mark.parametrize("name", ["alamosa", "  Alamosa County ", "ALAMOSA"])
async def test_names_match_loosely(deps: ScoutDeps, name: str) -> None:
    assert (await resolve(deps, kind="county", name=name)).count == 5


async def test_region_kind_also_finds_a_county(deps: ScoutDeps) -> None:
    assert (await resolve(deps, kind="region", name="Weld")).count == 5


async def test_bbox_keeps_cells_whose_center_is_inside(deps: ScoutDeps) -> None:
    box = BBox(min_lon=-104.0, min_lat=39.0, max_lon=-103.6, max_lat=39.5)  # the three west-most Lincoln cells
    summary = await resolve(deps, kind="bbox", bbox=box)
    assert sorted(deps.sets.get(summary.cell_set_id).cell_ids) == ["436U_894L", "436U_895L", "436U_896L"]
    assert "-104.0" in summary.applied


async def test_empty_bbox_is_a_set_of_zero_not_an_error(deps: ScoutDeps) -> None:
    box = BBox(min_lon=-103.0, min_lat=37.0, max_lon=-102.5, max_lat=37.5)
    summary = await resolve(deps, kind="bbox", bbox=box)
    assert summary.count == 0
    assert summary.stats == {}


async def test_all_of_colorado(deps: ScoutDeps) -> None:
    summary = await resolve(deps, kind="colorado")
    assert summary.count == 20
    assert summary.applied == "all of Colorado"


async def test_stats_give_the_extent_of_cell_centers(deps: ScoutDeps) -> None:
    summary = await resolve(deps, kind="county", name="Lincoln")
    assert summary.stats == {"min_lat": 39.2, "max_lat": 39.2, "min_lon": -103.95, "max_lon": -103.47}


async def test_each_call_gets_a_new_set_id(deps: ScoutDeps) -> None:
    a = await resolve(deps, kind="colorado")
    b = await resolve(deps, kind="colorado")
    assert a.cell_set_id != b.cell_set_id


# ---------------------------------------------------------------- errors the model can read


async def test_unknown_region_suggests_close_names(deps: ScoutDeps) -> None:
    with pytest.raises(ModelRetry) as err:
        await resolve(deps, kind="region", name="Eastern Colorad")
    assert "Eastern Colorad" in str(err.value)
    assert "eastern Colorado" in str(err.value)


async def test_unknown_county_lists_the_presets(deps: ScoutDeps) -> None:
    with pytest.raises(ModelRetry) as err:
        await resolve(deps, kind="county", name="Atlantis")
    assert "San Luis Valley" in str(err.value)


async def test_county_kind_does_not_match_a_preset(deps: ScoutDeps) -> None:
    with pytest.raises(ModelRetry, match="kind='region'"):
        await resolve(deps, kind="county", name="Western Slope")


@pytest.mark.parametrize(("query", "needs"), [({"kind": "region"}, "name"), ({"kind": "bbox"}, "bbox")])
async def test_missing_argument(deps: ScoutDeps, query: dict, needs: str) -> None:
    with pytest.raises(ModelRetry, match=needs):
        await resolve(deps, **query)


async def test_inverted_bbox(deps: ScoutDeps) -> None:
    box = BBox(min_lon=-103.0, min_lat=39.0, max_lon=-104.0, max_lat=39.5)
    with pytest.raises(ModelRetry, match="min_lon"):
        await resolve(deps, kind="bbox", bbox=box)


def test_unknown_cell_set_id(deps: ScoutDeps) -> None:
    with pytest.raises(ModelRetry) as err:
        cell_set(ctx(deps), "s99")
    assert "s99" in str(err.value)
    assert "resolve_area" in str(err.value)


async def test_cell_set_lookup_returns_the_set(deps: ScoutDeps) -> None:
    summary = await resolve(deps, kind="county", name="Weld")
    assert list(cell_set(ctx(deps), summary.cell_set_id).cell_ids) == WELD


# ---------------------------------------------------------------- through a real agent run


async def test_model_reads_the_error_and_recovers(store: Store) -> None:
    """A scripted model asks for an unknown region, reads the reply, then asks for a real one."""
    replies: list[str] = []

    def script(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls = sum(isinstance(p, ToolCallPart) for m in messages for p in m.parts)
        if calls == 0:
            return ModelResponse(parts=[ToolCallPart("resolve_area", {"q": {"kind": "region", "name": "Est CO"}})])
        if calls == 1:
            # What the model sees in answer to its first call: the tool's reply to that call id.
            replies.extend(
                p.model_response() if isinstance(p, RetryPromptPart) else str(p.content)
                for p in messages[-1].parts
                if isinstance(p, RetryPromptPart | ToolReturnPart)
            )
            return ModelResponse(parts=[ToolCallPart("resolve_area", {"q": {"kind": "region", "name": "Weld"}})])
        return ModelResponse(parts=[TextPart("done")])

    agent = Agent(FunctionModel(script), deps_type=ScoutDeps, toolsets=[scout_tools])
    deps = ScoutDeps(store=store, sets=CellSets())
    result = await agent.run("find cells", deps=deps)
    assert result.output == "done"
    assert len(replies) == 1
    assert "No region or county named 'Est CO'" in replies[0]
    assert "Traceback" not in replies[0]
    assert list(deps.sets.get("s1").cell_ids) == WELD  # the failed call made no set; the second made s1


# ---------------------------------------------------------------- boxes that reach the state line


@pytest.fixture
def border_store(tmp_path) -> Store:
    """Two cells near the Wyoming line: one with its center just north of 41 N, as six real cells have."""
    import json

    import pyarrow.parquet as pq

    from extract.regions import build_regions
    from tests.fixtures.build_fixture_store import cells_table, fixture_cells

    cells = fixture_cells()[:2]
    cells[0] |= {"cell_id": "456U_878L", "lat": 41.0028, "lon": -104.3604, "county": "Weld"}
    cells[1] |= {"cell_id": "455U_878L", "lat": 40.9100, "lon": -104.3604, "county": "Weld"}
    pq.write_table(cells_table(cells), tmp_path / "cells.parquet")
    (tmp_path / "regions.json").write_text(json.dumps(build_regions(cells, ())))
    return Store(tmp_path)


async def test_box_reaching_the_state_line_takes_cells_centered_just_north_of_it(border_store: Store) -> None:
    deps = ScoutDeps(store=border_store)
    box = BBox(min_lon=-104.5, min_lat=40.8, max_lon=-104.2, max_lat=41.0)
    summary = await resolve(deps, kind="bbox", bbox=box)
    assert list(deps.sets.get(summary.cell_set_id).cell_ids) == ["455U_878L", "456U_878L"]
    assert "41.0" in summary.applied


async def test_box_short_of_the_state_line_is_not_stretched(border_store: Store) -> None:
    deps = ScoutDeps(store=border_store)
    box = BBox(min_lon=-104.5, min_lat=40.8, max_lon=-104.2, max_lat=40.999)
    summary = await resolve(deps, kind="bbox", bbox=box)
    assert list(deps.sets.get(summary.cell_set_id).cell_ids) == ["455U_878L"]


# ---------------------------------------------------------------- filter_terrain


async def terrain(deps: ScoutDeps, **f):
    return await filter_terrain(ctx(deps), TerrainFilter(**f))


async def test_flat_default_on_eastern_colorado(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="region", name="eastern Colorado")
    summary = await terrain(deps, cell_set_id=area.cell_set_id)
    # Lincoln: all five, including 436U_894L exactly on both limits. Weld: 450U_900L has no terrain data,
    # 450U_898L is too steep.
    assert sorted(deps.sets.get(summary.cell_set_id).cell_ids) == [*LINCOLN, "450U_899L", "450U_901L", "450U_902L"]
    assert summary.count == 8
    assert summary.dropped_no_data == 1
    assert summary.parent_id == area.cell_set_id
    assert summary.applied == "slope_p90_deg <= 5.0 and flat_fraction >= 0.6"


async def test_flat_default_on_all_of_colorado(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    summary = await terrain(deps, cell_set_id=area.cell_set_id)
    assert summary.count == 11  # 3 Alamosa + 5 Lincoln + 3 Weld; Mesa's flattest cell misses by 0.01


async def test_filters_chain_through_parent_id(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="region", name="eastern Colorado")
    flat = await terrain(deps, cell_set_id=area.cell_set_id)
    south = await terrain(deps, cell_set_id=flat.cell_set_id, min_south_fraction=0.1)
    assert list(deps.sets.get(south.cell_set_id).cell_ids) == ["436U_893L", "436U_894L", "450U_902L"]
    assert south.parent_id == flat.cell_set_id
    assert south.dropped_no_data == 0  # the cell without data was already dropped
    assert south.applied.endswith("and south_fraction >= 0.1")


async def test_custom_limits(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="county", name="Mesa")
    summary = await terrain(deps, cell_set_id=area.cell_set_id, max_slope_p90_deg=10.0, min_flat_fraction=0.4)
    assert list(deps.sets.get(summary.cell_set_id).cell_ids) == MESA[:3]
    assert summary.applied == "slope_p90_deg <= 10.0 and flat_fraction >= 0.4"


async def test_stats_describe_the_kept_cells(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="region", name="eastern Colorado")
    stats = (await terrain(deps, cell_set_id=area.cell_set_id)).stats
    assert stats == {
        "slope_p90_deg_min": 2.2,
        "slope_p90_deg_median": 3.25,
        "slope_p90_deg_max": 5.0,
        "flat_fraction_min": 0.6,
        "flat_fraction_median": pytest.approx(0.89),
        "flat_fraction_max": 0.97,
    }


async def test_nothing_left_is_a_count_of_zero(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="county", name="Mesa")
    summary = await terrain(deps, cell_set_id=area.cell_set_id, max_slope_p90_deg=1.0)
    assert summary.count == 0
    assert summary.stats == {}


async def test_filter_on_an_unknown_set(deps: ScoutDeps) -> None:
    with pytest.raises(ModelRetry, match="s42"):
        await terrain(deps, cell_set_id="s42")


# ---------------------------------------------------------------- filter_development


async def development(deps: ScoutDeps, **f):
    return await filter_development(ctx(deps), DevelopmentFilter(**f))


async def test_max_distance_keeps_cells_at_or_under_it(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    summary = await development(deps, cell_set_id=area.cell_set_id, max_distance_km=10.0)
    kept = deps.sets.get(summary.cell_set_id).cell_ids
    assert summary.count == 12
    assert "432U_937L" in kept and "432U_938L" in kept  # 10.0 and 9.9 km
    assert "432U_936L" not in kept  # 10.1 km
    assert summary.dropped_no_data == 1  # Mesa's west-most cell
    assert summary.applied == "dev_distance_km <= 10.0"


async def test_min_and_max_distance(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    summary = await development(deps, cell_set_id=area.cell_set_id, max_distance_km=10.0, min_distance_km=2.0)
    assert list(deps.sets.get(summary.cell_set_id).cell_ids) == [
        "416U_920L",
        "416U_921L",
        "432U_937L",
        "432U_938L",
        "436U_894L",
        "436U_895L",
        "450U_899L",
        "450U_900L",
    ]
    assert summary.applied == "dev_distance_km <= 10.0 and dev_distance_km >= 2.0"


async def test_development_chains_after_terrain(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="region", name="eastern Colorado")
    flat = await terrain(deps, cell_set_id=area.cell_set_id)
    near = await development(deps, cell_set_id=flat.cell_set_id, max_distance_km=5.0)
    assert list(deps.sets.get(near.cell_set_id).cell_ids) == ["436U_893L", "436U_894L", "450U_901L", "450U_902L"]
    assert near.parent_id == flat.cell_set_id


async def test_development_stats(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    stats = (await development(deps, cell_set_id=area.cell_set_id, max_distance_km=10.0)).stats
    assert stats == {"dev_distance_km_min": 0.6, "dev_distance_km_median": 3.6, "dev_distance_km_max": 10.0}


async def test_min_above_max_is_an_error_the_model_can_fix(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    with pytest.raises(ModelRetry, match="min_distance_km"):
        await development(deps, cell_set_id=area.cell_set_id, max_distance_km=5.0, min_distance_km=8.0)


# ---------------------------------------------------------------- measure_distance

LINCOLN_WEST = (39.20, -103.95)  # 436U_896L
WELD_WEST = (40.45, -104.75)  # 450U_902L


async def test_cell_to_cell(deps: ScoutDeps) -> None:
    result = await measure_distance(ctx(deps), DistanceQuery(from_cell="436U_896L", to_cell="450U_902L"))
    assert result.from_cell == "436U_896L" and result.to == "450U_902L"
    assert result.distance_km == pytest.approx(haversine_km(*LINCOLN_WEST, *WELD_WEST), abs=0.005)


async def test_cell_to_point(deps: ScoutDeps) -> None:
    result = await measure_distance(ctx(deps), DistanceQuery(from_cell="436U_896L", to_point=(-104.99, 39.74)))
    assert result.to == "39.7400, -104.9900"
    assert result.distance_km == pytest.approx(haversine_km(*LINCOLN_WEST, 39.74, -104.99), abs=0.005)


async def test_distance_to_itself_is_zero(deps: ScoutDeps) -> None:
    result = await measure_distance(ctx(deps), DistanceQuery(from_cell="436U_896L", to_cell="436U_896L"))
    assert result.distance_km == 0.0


@pytest.mark.parametrize("field", ["from_cell", "to_cell"])
async def test_unknown_cell(deps: ScoutDeps, field: str) -> None:
    q = {"from_cell": "436U_896L", "to_cell": "436U_896L"} | {field: "999U_999L"}
    with pytest.raises(ModelRetry, match="999U_999L"):
        await measure_distance(ctx(deps), DistanceQuery(**q))


# ---------------------------------------------------------------- filter_vegetation


async def vegetation(deps: ScoutDeps, **f):
    return await filter_vegetation(ctx(deps), VegetationFilter(**f))


async def test_vegetation_keeps_cells_at_or_under_the_dense_fraction(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    summary = await vegetation(deps, cell_set_id=area.cell_set_id)
    kept = deps.sets.get(summary.cell_set_id).cell_ids
    assert summary.count == 12
    assert "416U_920L" in kept  # exactly 0.2
    assert "450U_899L" not in kept  # 0.21
    assert summary.applied == "dense_veg_fraction <= 0.2"


async def test_null_vegetation_is_dropped_and_counted(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    summary = await vegetation(deps, cell_set_id=area.cell_set_id, max_dense_veg_fraction=1.0)
    kept = deps.sets.get(summary.cell_set_id).cell_ids
    assert summary.count == 18 and summary.dropped_no_data == 2
    assert "436U_892L" not in kept  # empty product
    assert "432U_937L" not in kept  # under the 0.5 clear fraction


async def test_vegetation_stats_count_winter_imagery(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    stats = (await vegetation(deps, cell_set_id=area.cell_set_id)).stats
    assert stats == {
        "dense_veg_fraction_min": 0.01,
        "dense_veg_fraction_median": 0.05,
        "dense_veg_fraction_max": 0.2,
        "winter_imagery_cells": 5,
        "snow_risk_cells": 6,  # the 5 winter cells and Mesa's mountain cell imaged in April
    }


async def test_vegetation_chains_after_terrain(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="region", name="eastern Colorado")
    flat = await terrain(deps, cell_set_id=area.cell_set_id)
    low = await vegetation(deps, cell_set_id=flat.cell_set_id)
    assert list(deps.sets.get(low.cell_set_id).cell_ids) == [
        "436U_893L",
        "436U_894L",
        "436U_895L",
        "436U_896L",
        "450U_901L",
    ]
    assert low.parent_id == flat.cell_set_id
    assert low.dropped_no_data == 1
    assert low.stats["winter_imagery_cells"] == 1  # 436U_894L, February 2020
    assert low.stats["snow_risk_cells"] == 1


async def test_vegetation_on_an_empty_set(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="county", name="Mesa")
    none = await vegetation(deps, cell_set_id=area.cell_set_id, max_dense_veg_fraction=0.0)
    assert none.count == 0
    assert none.stats["winter_imagery_cells"] == 0
    assert none.stats["snow_risk_cells"] == 0


# ---------------------------------------------------------------- find_similar


async def similar(deps: ScoutDeps, **q):
    return await find_similar(ctx(deps), SimilarityQuery(**q))


async def test_reference_cell_ranks_first_then_its_lookalikes(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    result = await similar(deps, cell_set_id=area.cell_set_id, reference_cell="436U_894L", top_k=4)
    assert result.reference == "436U_894L"
    assert result.reference_fragment_id == "436U_894L:0:0"  # the four fragments tie on distance; first id wins
    assert result.cells[0].cell_id == "436U_894L" and result.cells[0].score == pytest.approx(1.0, abs=1e-4)
    assert {c.cell_id for c in result.cells[1:]} <= {f"436U_{n}L" for n in range(892, 897)}  # Lincoln looks alike
    assert [c.score for c in result.cells] == sorted((c.score for c in result.cells), reverse=True)
    assert result.searched == 80  # 20 cells x 4 fragments
    assert result.reference_imagery_date == "2020-02-11"
    assert result.cells[0].fragment_imagery_date == "2020-02-11"


async def test_similarity_respects_the_cell_set(deps: ScoutDeps) -> None:
    weld = await resolve(deps, kind="county", name="Weld")
    result = await similar(deps, cell_set_id=weld.cell_set_id, reference_cell="436U_894L", top_k=10)
    assert {c.cell_id for c in result.cells} == {f"450U_{n}L" for n in range(898, 903)}
    assert result.searched == 20


async def test_similar_set_is_a_cell_set_that_carries_scores(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    result = await similar(deps, cell_set_id=area.cell_set_id, reference_cell="436U_894L", top_k=3)
    s = deps.sets.get(result.cell_set_id)
    assert s.parent_id == area.cell_set_id
    assert set(s.cell_ids) == {c.cell_id for c in result.cells}
    assert s.applied == "top 3 by similarity to 436U_894L"
    assert s.similarity == {c.cell_id: (c.score, c.fragment_id) for c in result.cells}
    assert s.similarity_reference == "436U_894L"


async def test_later_filters_keep_the_similarity_scores(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    result = await similar(deps, cell_set_id=area.cell_set_id, reference_cell="436U_894L", top_k=6)
    flat = await terrain(deps, cell_set_id=result.cell_set_id)
    s = deps.sets.get(flat.cell_set_id)
    assert s.similarity is not None and set(s.similarity) == set(s.cell_ids)
    assert s.similarity_reference == "436U_894L"


async def test_reference_point_uses_the_nearest_fragment(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    # 436U_894L's center is 39.20, -103.71; its north-east fragment sits about 1.7 km north and east
    result = await similar(deps, cell_set_id=area.cell_set_id, reference_point=(-103.70, 39.21), top_k=1)
    assert result.reference == "39.2100, -103.7000"
    assert result.reference_fragment_id == "436U_894L:0:342"
    assert result.cells[0].cell_id == "436U_894L"


async def test_point_far_from_every_fragment_is_an_error_the_model_can_fix(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    with pytest.raises(ModelRetry, match="reference_cell"):
        await similar(deps, cell_set_id=area.cell_set_id, reference_point=(-105.0, 38.0))


async def test_unknown_reference_cell_is_an_error_the_model_can_fix(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    with pytest.raises(ModelRetry, match="999U_999L"):
        await similar(deps, cell_set_id=area.cell_set_id, reference_cell="999U_999L")


async def test_reference_site_searches_from_its_fragment(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    result = await similar(deps, cell_set_id=area.cell_set_id, reference_site="Fixture Solar One", top_k=3)
    assert result.reference == "Fixture Solar One"
    assert result.reference_fragment_id == "436U_894L:0:342"
    assert result.cells[0].cell_id == "436U_894L"
    assert deps.sets.get(result.cell_set_id).similarity_reference == "Fixture Solar One"


async def test_reference_site_names_ignore_case(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    result = await similar(deps, cell_set_id=area.cell_set_id, reference_site="fixture solar one", top_k=1)
    assert result.reference == "Fixture Solar One"


async def test_unknown_reference_site_lists_the_known_ones(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    with pytest.raises(ModelRetry, match="Fixture Solar One"):
        await similar(deps, cell_set_id=area.cell_set_id, reference_site="Comanche Solar")


# ---------------------------------------------------------------- rank_cells


async def rank(deps: ScoutDeps, **r):
    return await rank_cells(ctx(deps), RankRequest(**r))


async def test_flatness_alone_orders_by_flat_fraction_with_ties_on_cell_id(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    result = await rank(deps, cell_set_id=area.cell_set_id, weights={"flatness": 1.0})
    assert result.cell_set_id == area.cell_set_id
    assert result.ranked_from == 20
    # flat_fraction 0.97, 0.97, 0.95, 0.95, 0.92: equal scores fall back to cell_id order
    assert [c.evidence.cell_id for c in result.cells[:5]] == [
        "416U_919L",
        "436U_892L",
        "416U_920L",
        "436U_895L",
        "450U_899L",
    ]
    assert len(result.cells) == 10
    assert [c.rank for c in result.cells] == list(range(1, 11))
    assert result.cells[0].score == 1.0 and result.cells[0].terms == {"flatness": 1.0}
    assert all(0 <= c.terms["flatness"] <= 1 for c in result.cells)
    assert [c.score for c in result.cells] == sorted((c.score for c in result.cells), reverse=True)


async def test_ranked_cells_carry_full_evidence(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    result = await rank(deps, cell_set_id=area.cell_set_id, weights={"flatness": 1.0}, limit=1)
    (top,) = result.cells
    e = top.evidence
    assert e.cell_id == "416U_919L" and e.county == "Alamosa"
    assert e.terrain.flat_fraction == 0.97 and e.terrain.slope_p90_deg == 1.5
    assert e.development.dev_distance_km == 0.9
    assert e.vegetation.dense_veg_fraction == 0.45
    assert e.similarity is None


async def test_a_cell_missing_a_value_scores_0_on_that_term(deps: ScoutDeps) -> None:
    weld = await resolve(deps, kind="county", name="Weld")
    result = await rank(deps, cell_set_id=weld.cell_set_id, weights={"flatness": 1.0})
    last = result.cells[-1]
    assert last.evidence.cell_id == "450U_900L"  # no terrain data
    assert last.terms == {"flatness": 0.0}
    assert last.evidence.terrain.flat_fraction is None


async def test_several_weighted_terms(deps: ScoutDeps) -> None:
    lincoln = await resolve(deps, kind="county", name="Lincoln")
    result = await rank(
        deps, cell_set_id=lincoln.cell_set_id, weights={"flatness": 0.5, "low_vegetation": 0.5, "near_development": 1.0}
    )
    # 436U_895L (flat, bare, 8.5 km out) edges 436U_893L (nearest development at 0.8 km, but less flat);
    # 436U_892L is the flattest but the farthest (25 km) and has no vegetation data
    order = [c.evidence.cell_id for c in result.cells]
    assert order == ["436U_895L", "436U_893L", "436U_896L", "436U_894L", "436U_892L"]
    top = result.cells[0]
    t = top.terms
    assert set(t) == {"flatness", "low_vegetation", "near_development"}
    assert top.score == pytest.approx(
        (0.5 * t["flatness"] + 0.5 * t["low_vegetation"] + t["near_development"]) / 2, abs=1e-4
    )
    assert result.cells[1].terms["near_development"] == 1.0
    assert result.cells[-1].terms["low_vegetation"] == 0.0


async def test_similarity_term_on_a_set_from_find_similar(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    found = await similar(deps, cell_set_id=area.cell_set_id, reference_cell="436U_894L", top_k=5)
    result = await rank(deps, cell_set_id=found.cell_set_id, weights={"similarity": 1.0})
    assert [c.evidence.cell_id for c in result.cells] == [c.cell_id for c in found.cells]
    top = result.cells[0].evidence.similarity
    assert top.reference == "436U_894L"
    assert top.score == found.cells[0].score
    assert top.fragment_id == found.cells[0].fragment_id
    assert top.fragment_imagery_date == "2020-02-11" and top.fragment_imagery_season == "winter"


async def test_similarity_term_survives_later_filters(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    found = await similar(deps, cell_set_id=area.cell_set_id, reference_cell="436U_894L", top_k=8)
    flat = await terrain(deps, cell_set_id=found.cell_set_id)
    result = await rank(deps, cell_set_id=flat.cell_set_id, weights={"similarity": 1.0, "flatness": 0.5})
    assert result.ranked_from == flat.count
    assert all(c.evidence.similarity is not None for c in result.cells)


async def test_similarity_term_on_any_other_set_is_an_error_the_model_can_fix(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    with pytest.raises(ModelRetry, match="find_similar"):
        await rank(deps, cell_set_id=area.cell_set_id, weights={"similarity": 1.0})


async def test_a_zero_similarity_weight_needs_no_similarity_set(deps: ScoutDeps) -> None:
    area = await resolve(deps, kind="colorado")
    result = await rank(deps, cell_set_id=area.cell_set_id, weights={"flatness": 1.0, "similarity": 0.0})
    assert result.cells[0].terms == {"flatness": 1.0}


async def test_ranking_an_empty_set_returns_no_cells(deps: ScoutDeps) -> None:
    empty = await resolve(deps, kind="bbox", bbox=BBox(min_lon=-107.0, min_lat=38.0, max_lon=-106.9, max_lat=38.1))
    result = await rank(deps, cell_set_id=empty.cell_set_id, weights={"flatness": 1.0})
    assert result.ranked_from == 0 and result.cells == []


async def test_rank_on_an_unknown_set(deps: ScoutDeps) -> None:
    with pytest.raises(ModelRetry, match="No cell set 's9'"):
        await rank(deps, cell_set_id="s9", weights={"flatness": 1.0})


# ---------------------------------------------------------------- describe_cells


async def describe(deps: ScoutDeps, ids: list[str]):
    return await describe_cells(ctx(deps), CellIds(cell_ids=ids))


async def test_describe_returns_evidence_in_the_order_asked(deps: ScoutDeps) -> None:
    cells = await describe(deps, ["450U_902L", "416U_919L"])
    assert [c.cell_id for c in cells] == ["450U_902L", "416U_919L"]
    assert cells[0].county == "Weld" and cells[0].development.dev_distance_km == 0.6
    assert cells[1].vegetation.imagery_season in {"winter", "spring", "summer", "autumn"}
    assert all(c.similarity is None for c in cells)


async def test_describe_keeps_one_copy_of_a_repeated_id(deps: ScoutDeps) -> None:
    cells = await describe(deps, ["416U_919L", "416U_919L"])
    assert [c.cell_id for c in cells] == ["416U_919L"]


async def test_describe_shows_missing_values_as_null(deps: ScoutDeps) -> None:
    (no_dev,) = await describe(deps, ["432U_940L"])
    assert no_dev.development.dev_distance_km is None
    (no_veg,) = await describe(deps, ["432U_937L"])
    assert no_veg.vegetation.dense_veg_fraction is None


async def test_describe_unknown_ids_names_them(deps: ScoutDeps) -> None:
    with pytest.raises(ModelRetry, match=r"999U_1L.*998U_2L|998U_2L.*999U_1L"):
        await describe(deps, ["416U_919L", "999U_1L", "998U_2L"])
