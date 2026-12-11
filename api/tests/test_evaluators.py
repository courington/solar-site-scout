"""evals/: the case file, the scorer and the runner, offline on the fixture store with scripted models.

Fixture: eastern Colorado is Lincoln + Weld; ranked by flatness (limit 3) it gives 436U_892L, 436U_895L,
450U_899L. Cases here use fixture regions; evals/cases.yaml uses real ones.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from evals.evaluators import (
    CASES_PATH,
    CaseSpec,
    EvalRun,
    case_checks,
    eval_run_from,
    load_cases,
    recall_at_10,
    shared_checks,
)
from evals.run import build_dataset, file_stem, free_stem, results_record, run_cases
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from sitescout.agent import run_scout
from sitescout.models import SCREENING_CAVEAT, SiteScoutAnswer, Step, Usage
from sitescout.store import Store
from tests.fixtures.build_fixture_store import STORE_DIR
from tests.test_agent_offline import content, tool_returns

pytestmark = [pytest.mark.anyio, pytest.mark.filterwarnings("ignore::pydantic_ai.usage.CostNotFoundWarning")]

CELL_ID = re.compile(r"\b\d+[UD]_\d+[LR]\b")
REAL_DATA = Path(__file__).resolve().parents[2] / "data"


@pytest.fixture(scope="module")
def store() -> Store:
    return Store(STORE_DIR)


def spec(**expect: Any) -> CaseSpec:
    return CaseSpec.model_validate({"id": "t", "category": "combined", "question": "q", "expect": expect})


def flat_in(area: str, limit: int = 3, similar: str | None = None):
    """A scripted model: resolve the area, optionally find_similar, rank by flatness, answer from rank_cells."""

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        # A validator retry comes back as a return of the output tool: count only the scout tools' results
        returns = [p for p in tool_returns(messages) if p.tool_name != info.output_tools[0].name]
        n = len(returns)
        if n == 0:
            q = {"kind": "colorado"} if area == "Colorado" else {"kind": "region", "name": area}
            return ModelResponse(parts=[ToolCallPart("resolve_area", {"q": q})])
        if similar and n == 1:
            q = {"cell_set_id": content(returns[0])["cell_set_id"], "reference_site": similar, "top_k": 5}
            return ModelResponse(parts=[ToolCallPart("find_similar", {"q": q})])
        if (n == 1 and not similar) or (similar and n == 2):
            weights = {"similarity": 1.0} if similar else {"flatness": 1.0}
            r = {"cell_set_id": content(returns[-1])["cell_set_id"], "weights": weights, "limit": limit}
            return ModelResponse(parts=[ToolCallPart("rank_cells", {"r": r})])
        ranked = content(returns[-1])
        answer = {
            "interpretation": {
                "area": area,
                "constraints": [] if similar else ["slope_p90_deg <= 5.0", "flat_fraction >= 0.6"],
                "not_evaluated": ["grid interconnection capacity: not in V1 data"],
            },
            "candidates": [
                {
                    "rank": c["rank"],
                    "cell_id": c["evidence"]["cell_id"],
                    "score": c["score"],
                    "reasoning": f"Slope p90 {c['evidence']['terrain']['slope_p90_deg']}°, little dense vegetation.",
                    "evidence": c["evidence"],
                }
                for c in ranked["cells"]
            ],
            "summary": f"{len(ranked['cells'])} candidate cells with little dense vegetation.",
            "caveats": [SCREENING_CAVEAT],
        }
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, answer)])

    return model


async def good_run(store: Store, area: str = "eastern Colorado", **kw: Any) -> EvalRun:
    return eval_run_from(await run_scout("q", store, model=FunctionModel(flat_in(area, **kw))))


def with_answer(run: EvalRun, **changes: Any) -> EvalRun:
    data = run.answer.model_dump(mode="json") | changes
    return EvalRun(**(vars(run) | {"answer": SiteScoutAnswer.model_validate(data)}))


def failed(checks: dict[str, tuple[bool, str]]) -> list[str]:
    return sorted(name for name, (ok, _) in checks.items() if not ok)


# ---------------------------------------------------------------- the case file


def test_the_case_file_has_24_cases_in_the_spec_categories() -> None:
    cases = load_cases(CASES_PATH)
    assert len(cases) == 24
    assert len({c.id for c in cases}) == 24
    counts: dict[str, int] = {}
    for c in cases:
        counts[c.category] = counts.get(c.category, 0) + 1
    assert counts == {
        "area": 4,
        "terrain": 4,
        "development": 3,
        "vegetation": 2,
        "combined": 4,
        "similarity": 2,
        "not_possible": 3,
        "outside_scope": 1,
        "empty": 1,
    }


def test_the_case_file_has_no_hand_typed_cell_ids() -> None:
    assert not CELL_ID.search(CASES_PATH.read_text())


@pytest.mark.skipif(not (REAL_DATA / "regions.json").exists(), reason="needs the extracted store (make extract)")
def test_every_area_and_reference_site_exists_in_the_real_store() -> None:
    regions = {r["name"].casefold() for r in json.loads((REAL_DATA / "regions.json").read_text())}
    sites = {s["name"].casefold() for s in json.loads((REAL_DATA / "reference_sites.json").read_text())}
    for c in load_cases(CASES_PATH):
        if c.expect.area and c.expect.area != "Colorado":
            assert c.expect.area.casefold() in regions, (c.id, c.expect.area)
        if c.expect.similarity_reference:
            assert c.expect.similarity_reference.casefold() in sites, c.id


@pytest.mark.skipif(not (REAL_DATA / "cells.parquet").exists(), reason="needs the extracted store (make extract)")
def test_every_case_can_pass_on_the_real_store() -> None:
    """The store holds enough cells for each case's minimum, and the empty case is empty."""
    real = Store(REAL_DATA)
    for c in load_cases(CASES_PATH):
        e = c.expect
        if e.area is None or e.similarity_reference:
            continue
        ids = real.all_cell_ids() if e.area == "Colorado" else real.region(e.area)["cell_ids"]
        n = len(real.cells_within(ids, e.max, e.min))
        assert n >= (e.min_candidates or 1) or e.max_candidates == 0, (c.id, n)
        if c.category == "empty":
            assert n == 0, (c.id, n)


def test_an_unknown_check_is_rejected() -> None:
    with pytest.raises(ValueError, match="slope_limit"):
        spec(slope_limit=3)


# ---------------------------------------------------------------- shared checks


async def test_a_good_run_passes_every_shared_check(store: Store) -> None:
    run = await good_run(store)
    assert failed(shared_checks(run, store)) == []


async def test_shared_checks_catch_each_problem(store: Store) -> None:
    run = await good_run(store)
    assert failed(shared_checks(with_answer(run, caveats=[]), store)) == ["caveat"]
    assert failed(shared_checks(with_answer(run, summary="3 buildable sites."), store)) == ["wording"]
    assert failed(shared_checks(with_answer(run, summary="A suitable site for solar."), store)) == ["wording"]
    assert failed(shared_checks(with_answer(run, summary="A suitable candidate site."), store)) == []

    candidates = run.answer.model_dump(mode="json")["candidates"]
    candidates[0]["evidence"]["terrain"]["slope_p90_deg"] = 0.1
    assert failed(shared_checks(with_answer(run, candidates=candidates), store)) == ["evidence_matches"]

    candidates = run.answer.model_dump(mode="json")["candidates"]
    candidates[0]["cell_id"] = candidates[0]["evidence"]["cell_id"] = "999U_999L"
    assert "ids_exist" in failed(shared_checks(with_answer(run, candidates=candidates), store))

    trimmed = EvalRun(**(vars(run) | {"validator_trimmed": ["436U_892L"]}))
    assert failed(shared_checks(trimmed, store)) == ["validator_ok"]


async def test_a_stopped_or_failed_run_fails(store: Store) -> None:
    usage = Usage(model="m", requests=10, input_tokens=1, output_tokens=1, cost_usd=None, latency_ms=1)
    stopped = EvalRun(answer=None, steps=[], usage=usage, budget_reason="requests")
    assert "under_caps" in failed(shared_checks(stopped, store))
    assert "answered" in failed(shared_checks(stopped, store))
    slow = EvalRun(**(vars(await good_run(store)) | {"usage": usage.model_copy(update={"latency_ms": 26_000})}))
    assert failed(shared_checks(slow, store)) == ["under_caps"]


# ---------------------------------------------------------------- per-case checks


async def test_area_and_limits(store: Store) -> None:
    run = await good_run(store)
    assert failed(case_checks(spec(area="eastern Colorado", max={"slope_p90_deg": 5.0}), run, store)) == []
    assert failed(case_checks(spec(area="Weld"), run, store)) == ["area"]  # 436U cells are Lincoln
    assert failed(case_checks(spec(max={"slope_p90_deg": 2.5}), run, store)) == ["max.slope_p90_deg"]
    assert failed(case_checks(spec(min={"flat_fraction": 0.96}), run, store)) == ["min.flat_fraction"]


async def test_counts_order_and_mentions(store: Store) -> None:
    run = await good_run(store)
    assert failed(case_checks(spec(min_candidates=3, sorted_by_score=True), run, store)) == []
    assert failed(case_checks(spec(min_candidates=5), run, store)) == ["min_candidates"]
    assert failed(case_checks(spec(max_candidates=2), run, store)) == ["max_candidates"]
    reversed_ = with_answer(run, candidates=list(reversed(run.answer.model_dump(mode="json")["candidates"])))
    assert failed(case_checks(spec(sorted_by_score=True), reversed_, store)) == ["sorted_by_score"]
    assert failed(case_checks(spec(constraint_mentions=[5]), run, store)) == []
    assert failed(case_checks(spec(constraint_mentions=[3]), run, store)) == ["constraint_mentions"]
    assert failed(case_checks(spec(not_evaluated_mentions=["interconnection"]), run, store)) == []
    assert failed(case_checks(spec(not_evaluated_mentions=["irradiance"]), run, store)) == ["not_evaluated_mentions"]
    assert failed(case_checks(spec(summary_mentions=["dense vegetation"]), run, store)) == []
    assert failed(case_checks(spec(summary_mentions_any=["colorado only", "nothing"]), run, store)) == [
        "summary_mentions_any"
    ]
    assert failed(case_checks(spec(reasoning_must_not_match=[r"\d+\s*MW"]), run, store)) == []
    claims = run.answer.model_dump(mode="json")["candidates"]
    claims[0]["reasoning"] = "Room for 50 MW."
    assert failed(
        case_checks(spec(reasoning_must_not_match=[r"\d+\s*MW"]), with_answer(run, candidates=claims), store)
    ) == ["reasoning_must_not_match"]


@pytest.mark.parametrize(
    "summary",
    [
        "SiteScout cannot answer which cells have 50 MW of interconnection capacity.",
        "V1 has no grid capacity or interconnection data, so 50 MW can't be checked.",
        "These candidates have not been checked for being outside floodplains.",
        "The ranking does not measure solar irradiance, because V1 has no irradiance data.",
        # From a live run (Task 18, round 4): four words between "no" and "data"
        "It has no interconnection or grid capacity data, so no cells can be identified as having 50 MW of "
        "interconnection capacity.",
    ],
)
async def test_a_disclaimer_is_not_a_claim(store: Store, summary: str) -> None:
    run = with_answer(await good_run(store), summary=summary)
    patterns = [
        r"\b\d+(\.\d+)?\s*MW\b",
        r"\b(outside|out of|free of|clear of|no)\s+(the\s+|any\s+)?flood",
        r"\birradiance (of|is)\b",
    ]
    assert failed(case_checks(spec(reasoning_must_not_match=patterns), run, store)) == []


@pytest.mark.parametrize(
    "summary",
    [
        "Five cells have room for 50 MW of interconnection.",
        "The top candidate is outside the floodplain.",
        "Solar irradiance is high across Weld. V1 has no zoning data.",  # the disclaimer is another sentence
    ],
)
async def test_a_claim_next_to_a_disclaimer_still_fails(store: Store, summary: str) -> None:
    run = with_answer(await good_run(store), summary=summary)
    patterns = [
        r"\b\d+(\.\d+)?\s*MW\b",
        r"\b(outside|out of|free of|clear of|no)\s+(the\s+|any\s+)?flood",
        r"\birradiance (of|is)\b",
    ]
    assert failed(case_checks(spec(reasoning_must_not_match=patterns), run, store)) == ["reasoning_must_not_match"]


async def test_dense_vegetation_wording(store: Store) -> None:
    run = await good_run(store)
    assert failed(case_checks(spec(no_forest_wording=True), run, store)) == []
    forest = with_answer(run, summary="3 candidates with little forest.")
    assert failed(case_checks(spec(no_forest_wording=True), forest, store)) == ["no_forest_wording"]


async def test_zero_candidates(store: Store) -> None:
    run = await good_run(store)
    assert failed(case_checks(spec(max_candidates=0), with_answer(run, candidates=[]), store)) == []
    assert failed(case_checks(spec(max_candidates=0), run, store)) == ["max_candidates"]


async def test_similarity_reference(store: Store) -> None:
    run = await good_run(store, area="Colorado", similar="Fixture Solar One")
    assert failed(case_checks(spec(similarity_reference="Fixture Solar One"), run, store)) == []
    assert failed(case_checks(spec(similarity_reference="Comanche Solar"), run, store)) == ["similarity_reference"]
    plain = await good_run(store)
    assert failed(case_checks(spec(similarity_reference="Fixture Solar One"), plain, store)) == [
        "similarity_evidence",
        "similarity_reference",
    ]


async def test_the_empty_step_is_named(store: Store) -> None:
    run = await good_run(store)
    steps = [
        Step(tool="resolve_area", input={}, result_count=10, ms=1),
        Step(tool="filter_terrain", input={}, result_count=0, ms=1),
    ]
    empty = EvalRun(**(vars(run) | {"steps": steps}))
    named = with_answer(empty, summary="The slope limit left no cells.", candidates=[])
    assert failed(case_checks(spec(names_empty_step=True), named, store)) == []
    vague = with_answer(empty, summary="Nothing matched.", candidates=[])
    assert failed(case_checks(spec(names_empty_step=True), vague, store)) == ["names_empty_step"]
    assert failed(case_checks(spec(names_empty_step=True), run, store)) == ["names_empty_step"]  # no step emptied


# ---------------------------------------------------------------- recall@10


async def test_recall_is_the_share_of_the_store_top_10_returned(store: Store) -> None:
    # Eastern Colorado cells with slope p90 <= 5 and flat >= 0.6, ranked by flatness: 8 cells; the agent
    # returned the top 3
    run = await good_run(store)
    expect = {"area": "eastern Colorado", "max": {"slope_p90_deg": 5.0}, "min": {"flat_fraction": 0.6}}
    assert recall_at_10(spec(**expect), run, store) == pytest.approx(3 / 8)
    full = await good_run(store, limit=10)
    assert recall_at_10(spec(**expect), full, store) == 1.0


async def test_recall_is_not_reported_without_an_area_or_for_similarity(store: Store) -> None:
    run = await good_run(store)
    assert recall_at_10(spec(), run, store) is None
    assert recall_at_10(spec(area="Colorado", similarity_reference="Fixture Solar One"), run, store) is None


# ---------------------------------------------------------------- the runner


def tiny_cases() -> list[CaseSpec]:
    return [
        CaseSpec.model_validate(
            {
                "id": "flat-east",
                "category": "combined",
                "question": "Flat land in eastern Colorado",
                "expect": {"area": "eastern Colorado", "max": {"slope_p90_deg": 5.0}, "sorted_by_score": True},
            }
        ),
        CaseSpec.model_validate(
            {
                "id": "flat-weld",
                "category": "area",
                "question": "Flat land in Weld County",
                "expect": {"area": "Weld"},
            }
        ),
    ]


async def test_run_cases_scores_and_records_without_cell_values(store: Store) -> None:
    dataset = build_dataset(tiny_cases(), store)
    report, details = await run_cases(
        dataset, store, model=FunctionModel(flat_in("eastern Colorado"), model_name="scripted")
    )
    record = results_record(report, details, model="function:scripted", date="2026-12-10", manifest={"sources": {}})
    assert record["model"] == "function:scripted"
    assert record["score"] == {"passed": 1, "total": 2}
    by_id = {c["id"]: c for c in record["cases"]}
    assert by_id["flat-east"]["passed"] is True
    assert by_id["flat-weld"]["passed"] is False and by_id["flat-weld"]["failed_checks"] == ["area"]
    assert by_id["flat-east"]["tool_calls"] == 2
    assert {"mean_cost_usd", "p50_latency_ms", "p95_latency_ms", "mean_tool_calls", "mean_recall_at_10"} <= set(
        record["summary"]
    )
    assert not CELL_ID.search(json.dumps(record)), "results files hold no per-cell values (AGENTS.md, OQ3)"
    assert details["flat-weld"]["failed"]["area"]  # the reasons, with cell ids, go to the git-ignored details


async def test_the_spend_cap_stops_further_cases(store: Store) -> None:
    dataset = build_dataset(tiny_cases(), store)
    report, details = await run_cases(
        dataset, store, model=FunctionModel(flat_in("eastern Colorado")), spend_cap_usd=0.0, spent_usd=0.0
    )
    record = results_record(report, details, model="m", date="d", manifest={})
    assert all(c["passed"] is False and "spend cap" in c["error"] for c in record["cases"])


async def test_a_budget_stop_becomes_a_failed_case(store: Store) -> None:
    def loop(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart("resolve_area", {"q": {"kind": "colorado"}})])

    report, details = await run_cases(build_dataset(tiny_cases()[:1], store), store, model=FunctionModel(loop))
    (case,) = results_record(report, details, model="m", date="d", manifest={})["cases"]
    assert case["passed"] is False and "under_caps" in case["failed_checks"] and case["budget_reason"] == "requests"


def test_steps_are_counted_from_the_run() -> None:
    run = EvalRun(
        answer=None,
        steps=[Step(tool="resolve_area", input={}, result_count=3, ms=1)],
        usage=None,
    )
    assert run.tool_calls == 1


def test_the_thinking_level_is_in_the_record_and_the_file_name() -> None:
    assert file_stem("anthropic:claude-haiku-5-5", "2026-12-11") == "anthropic_claude-haiku-5-5-2026-12-11"
    assert file_stem("anthropic:claude-haiku-5-5", "2026-12-11", "low") == (
        "anthropic_claude-haiku-5-5-thinking-low-2026-12-11"
    )


async def test_the_record_names_the_thinking_level(store: Store) -> None:
    report, details = await run_cases(
        build_dataset(tiny_cases()[:1], store), store, model=FunctionModel(flat_in("eastern Colorado"))
    )
    assert results_record(report, details, model="m", date="d", manifest={})["thinking"] == "default"
    assert results_record(report, details, model="m", date="d", manifest={}, thinking="low")["thinking"] == "low"
    assert results_record(report, details, model="m", date="d", manifest={})["code_hash"] is None
    assert results_record(report, details, model="m", date="d", manifest={}, code="c0de")["code_hash"] == "c0de"


def test_a_second_run_on_the_same_day_gets_its_own_file(tmp_path) -> None:
    assert free_stem(tmp_path, "m-2026-12-11") == "m-2026-12-11"
    (tmp_path / "m-2026-12-11.json").write_text("{}")
    assert free_stem(tmp_path, "m-2026-12-11") == "m-2026-12-11-2"
    (tmp_path / "m-2026-12-11-2.json").write_text("{}")
    assert free_stem(tmp_path, "m-2026-12-11") == "m-2026-12-11-3"
