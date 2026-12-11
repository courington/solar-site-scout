"""validator.py: the output validator re-checks an answer against the run and the store (SPEC.md, Agent and Tools).

Each test builds a real run state with the tools on the fixture store, writes the answer a careful model would
(cell ids and reasoning; the server attaches evidence and scores), then breaks one thing. Eastern Colorado (Lincoln + Weld) ranked by flatness gives 436U_892L, 436U_895L, 450U_899L.
"""

from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai import ModelRetry
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from sitescout.agent import run_scout
from sitescout.models import SCREENING_CAVEAT, AgentAnswer, AreaQuery, CandidatePick, CellIds, RankRequest
from sitescout.store import Store
from sitescout.tools import ScoutDeps, describe_cells, rank_cells, resolve_area
from sitescout.validator import build_answer, check_answer, other_state, parse_constraint, validate_output
from tests.fixtures.build_fixture_store import STORE_DIR

pytestmark = [pytest.mark.anyio, pytest.mark.filterwarnings("ignore::pydantic_ai.usage.CostNotFoundWarning")]


@pytest.fixture(scope="module")
def store() -> Store:
    return Store(STORE_DIR)


async def ranked_run(store: Store) -> tuple[ScoutDeps, dict[str, Any]]:
    deps = ScoutDeps(store=store)
    ctx = SimpleNamespace(deps=deps)
    area = await resolve_area(ctx, AreaQuery(kind="region", name="eastern Colorado"))
    ranked = await rank_cells(ctx, RankRequest(cell_set_id=area.cell_set_id, weights={"flatness": 1.0}, limit=3))
    return deps, ranked.model_dump(mode="json")


def good_answer(ranked: dict[str, Any], **changes: Any) -> dict[str, Any]:
    answer = {
        "interpretation": {
            "area": "eastern Colorado preset",
            "constraints": ["slope p90 <= 5.0°", "flat fraction >= 0.6"],
            "not_evaluated": [],
        },
        "candidates": [
            {
                "cell_id": c["evidence"]["cell_id"],
                "reasoning": (
                    f"Slope p90 of {c['evidence']['terrain']['slope_p90_deg']}° with "
                    f"{round(c['evidence']['terrain']['flat_fraction'] * 100)}% of the cell at or under 5°; "
                    f"imagery from {c['evidence']['vegetation']['imagery_date']}."
                ),
            }
            for c in ranked["cells"]
        ],
        "summary": "3 candidate cells.",
        "caveats": [SCREENING_CAVEAT],
    }
    return answer | changes


def answer(data: dict[str, Any]) -> AgentAnswer:
    return AgentAnswer.model_validate(data)


# ---------------------------------------------------------------- a correct answer


async def test_a_correct_answer_has_no_failures(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    assert check_answer(deps, answer(good_answer(ranked))) == []


async def test_a_correct_answer_passes_untouched(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    a = answer(good_answer(ranked))
    assert await validate_output(SimpleNamespace(deps=deps), a) is a
    assert deps.validator_retries == 0


async def test_cells_from_describe_cells_count_as_from_this_run(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    await describe_cells(SimpleNamespace(deps=deps), CellIds(cell_ids=["450U_902L"]))
    data = good_answer(ranked)
    data["candidates"].append({"cell_id": "450U_902L", "reasoning": "Described on request."})
    assert check_answer(deps, answer(data)) == []


# ---------------------------------------------------------------- the four failure kinds


async def test_an_id_not_from_this_run_fails(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    data = good_answer(ranked)
    data["candidates"][0]["cell_id"] = "416U_919L"  # a real cell, but no tool returned it in this run
    (f,) = check_answer(deps, answer(data))
    assert f.kind == "unknown_id" and f.cell_id == "416U_919L"
    assert "rank_cells or describe_cells" in f.message


async def test_a_candidate_outside_a_stated_constraint_fails(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    data = good_answer(ranked)
    data["interpretation"]["constraints"].append("slope_p90_deg <= 2.5")  # 436U_895L has 2.8
    (f,) = check_answer(deps, answer(data))
    assert f.kind == "constraint" and f.cell_id == "436U_895L"
    assert "slope_p90_deg <= 2.5" in f.message and "2.8" in f.message


async def test_a_number_not_in_the_evidence_fails(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    data = good_answer(ranked)
    data["candidates"][0]["reasoning"] = "Slope p90 of 2.2° and 7.5 km from a town."
    (f,) = check_answer(deps, answer(data))
    assert f.kind == "reasoning" and f.cell_id == "436U_892L" and "7.5" in f.message


async def test_a_date_not_in_the_evidence_fails(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    data = good_answer(ranked)
    data["candidates"][0]["reasoning"] = "Imagery from 2024-07-01."
    (f,) = check_answer(deps, answer(data))
    assert f.kind == "reasoning" and "2024-07-01" in f.message


async def test_a_missing_caveat_fails(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    (f,) = check_answer(deps, answer(good_answer(ranked, caveats=["Screening only."])))
    assert f.kind == "caveat" and f.cell_id is None and SCREENING_CAVEAT in f.message


# ---------------------------------------------------------------- wording and scope


@pytest.mark.parametrize(
    "summary",
    [
        "Similarity is not evidence of solar use or suitability.",  # from a live run (Task 18, round 6)
        "This ranks visual likeness only: it does not show that any cell is suitable for solar.",
        "No cell here is guaranteed or connectable.",
        "These are buildable sites.",
    ],
)
async def test_banned_wording_fails_even_negated(store: Store, summary: str) -> None:
    deps, ranked = await ranked_run(store)
    (f,) = check_answer(deps, answer(good_answer(ranked, summary=summary)))
    assert f.kind == "wording" and f.cell_id is None and "banned wording" in f.message


async def test_suitable_next_to_candidate_and_banned_words_in_reasoning(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    assert check_answer(deps, answer(good_answer(ranked, summary="Three suitable candidate cells."))) == []
    data = good_answer(ranked)
    data["candidates"][1]["reasoning"] = "Flat and permitted."
    (f,) = check_answer(deps, answer(data))
    assert f.kind == "wording" and "permitted" in f.message


async def test_a_second_wording_failure_drops_those_sentences(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    deps.validator_retries = 1
    data = good_answer(ranked, summary="Three cells ranked by flatness. Not a measure of suitability.")
    data["candidates"][0]["reasoning"] += " Not guaranteed."
    trimmed = await validate_output(SimpleNamespace(deps=deps), answer(data))
    assert trimmed.summary == "Three cells ranked by flatness."
    assert "guaranteed" not in trimmed.candidates[0].reasoning and trimmed.candidates[0].reasoning
    assert len(trimmed.candidates) == 3 and deps.validator_trimmed == []


@pytest.mark.parametrize(
    ("question", "state"),
    [
        ("Find flat land near Cheyenne, Wyoming", "Wyoming"),
        ("Flat land near Cheyenne, WY", "WY"),
        ("Flat land in western Nebraska", "Nebraska"),
        ("Flat land in New Mexico near the border", "New Mexico"),
        ("Flat land in Kiowa County", None),
        ("Flat land in Washington County", None),  # a Colorado county
        ("Land along the Arkansas River", None),
        ("Flat land near Idaho Springs", None),
        ("Flat land near Ohio City", None),
        ("Flat land near the Utah border", None),
        ("Cells that look like Cogentrix of Alamosa", None),
    ],
)
def test_other_state(question: str, state: str | None) -> None:
    assert other_state(question) == state


async def test_candidates_for_another_state_fail_then_are_all_removed(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    deps.question = "Find flat land near Cheyenne, Wyoming"
    (f,) = check_answer(deps, answer(good_answer(ranked)))
    assert f.kind == "out_of_state" and "Wyoming" in f.message and "zero candidates" in f.message
    assert check_answer(deps, answer(good_answer(ranked, candidates=[]))) == []

    with pytest.raises(ModelRetry, match="Wyoming"):
        await validate_output(SimpleNamespace(deps=deps), answer(good_answer(ranked)))
    trimmed = await validate_output(SimpleNamespace(deps=deps), answer(good_answer(ranked)))
    assert trimmed.candidates == []
    assert deps.validator_trimmed == ["436U_892L", "436U_895L", "450U_899L"]
    assert build_answer(deps, trimmed).candidates == []


# ---------------------------------------------------------------- numbers within rounding


async def test_rounded_numbers_percentages_and_constraint_values_pass(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    data = good_answer(ranked)
    best = ranked["cells"][0]  # 436U_892L: slope p90 2.2, flat 0.97, dev 25.0, lat 39.2
    ev = best["evidence"]
    data["interpretation"]["constraints"].append("dev_distance_km <= 30")
    data["candidates"][0]["reasoning"] = (
        f"Slope p90 2.2°, 97% flat, {ev['development']['dev_distance_km']:.0f} km from development (limit 30 km), "
        f"rank {best['rank']}, score {best['score']}; cell 436U_892L at p90."
    )
    assert check_answer(deps, answer(data)) == []


# ---------------------------------------------------------------- the server attaches the numbers


def test_the_model_writes_no_numbers_for_a_candidate() -> None:
    assert set(CandidatePick.model_fields) == {"cell_id", "reasoning"}
    pick = CandidatePick.model_validate({"cell_id": "436U_892L", "reasoning": "Flat.", "score": 0.99, "evidence": {}})
    assert not hasattr(pick, "score") and not hasattr(pick, "evidence")  # anything else the model sends is dropped


async def test_build_answer_attaches_stored_evidence_and_rank_scores(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    built = build_answer(deps, answer(good_answer(ranked)))
    assert [(c.rank, c.cell_id, c.score) for c in built.candidates] == [
        (r["rank"], r["evidence"]["cell_id"], r["score"]) for r in ranked["cells"]
    ]
    assert [c.terms for c in built.candidates] == [r["terms"] for r in ranked["cells"]]
    assert all(c.terms for c in built.candidates)
    assert [c.evidence.model_dump(mode="json") for c in built.candidates] == [r["evidence"] for r in ranked["cells"]]
    assert built.candidates[0].reasoning.startswith("Slope p90 of 2.2°")


async def test_build_answer_orders_by_score_whatever_order_the_model_wrote(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    data = good_answer(ranked)
    data["candidates"].reverse()
    built = build_answer(deps, answer(data))
    assert [c.cell_id for c in built.candidates] == ["436U_892L", "436U_895L", "450U_899L"]
    assert [c.rank for c in built.candidates] == [1, 2, 3]


async def test_a_described_cell_has_no_score_and_follows_the_ranked_ones(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    await describe_cells(SimpleNamespace(deps=deps), CellIds(cell_ids=["450U_902L"]))
    data = good_answer(ranked)
    data["candidates"].insert(0, {"cell_id": "450U_902L", "reasoning": "Described on request."})
    last = build_answer(deps, answer(data)).candidates[-1]
    assert (last.rank, last.cell_id, last.score, last.terms) == (4, "450U_902L", None, {})


async def test_a_cell_picked_twice_counts_once(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    data = good_answer(ranked)
    data["candidates"].append({"cell_id": "436U_892L", "reasoning": "Again."})
    assert len(build_answer(deps, answer(data)).candidates) == 3


async def test_a_trimmed_answer_keeps_the_remaining_ranks(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    deps.validator_trimmed = ["436U_892L"]
    data = good_answer(ranked)
    data["candidates"] = data["candidates"][1:]
    built = build_answer(deps, answer(data))
    assert [(c.rank, c.cell_id) for c in built.candidates] == [(2, "436U_895L"), (3, "450U_899L")]


# ---------------------------------------------------------------- retry, then trim


async def test_the_first_failure_asks_the_model_to_retry_with_the_reason(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    data = good_answer(ranked)
    data["candidates"][0]["reasoning"] = "7.5 km from a town."
    with pytest.raises(ModelRetry, match=r"436U_892L.*7\.5"):
        await validate_output(SimpleNamespace(deps=deps), answer(data))
    assert deps.validator_retries == 1


async def test_a_second_failure_trims_the_failing_candidates_and_says_why(store: Store) -> None:
    deps, ranked = await ranked_run(store)
    deps.validator_retries = 1  # the model already had its retry
    data = good_answer(ranked, caveats=[])
    data["candidates"][0]["reasoning"] = "7.5 km from a town."
    trimmed = await validate_output(SimpleNamespace(deps=deps), answer(data))
    assert [c.cell_id for c in trimmed.candidates] == ["436U_895L", "450U_899L"]
    assert SCREENING_CAVEAT in trimmed.caveats
    assert any("436U_892L" in c and "removed" in c for c in trimmed.caveats)
    assert deps.validator_trimmed == ["436U_892L"]


# ---------------------------------------------------------------- constraint parsing


@pytest.mark.parametrize(
    ("text", "parsed"),
    [
        ("slope p90 <= 5.0°", [("terrain.slope_p90_deg", "<=", 5.0)]),
        (
            "slope_p90_deg <= 5.0 and flat_fraction >= 0.6",
            [("terrain.slope_p90_deg", "<=", 5.0), ("terrain.flat_fraction", ">=", 0.6)],
        ),
        ("flat fraction ≥ 0.6", [("terrain.flat_fraction", ">=", 0.6)]),
        ("dense vegetation <= 0.2", [("vegetation.dense_veg_fraction", "<=", 0.2)]),
        ("dense_veg_fraction <= 0.2", [("vegetation.dense_veg_fraction", "<=", 0.2)]),
        ("distance to lit area <= 10 km", [("development.dev_distance_km", "<=", 10.0)]),
        ("dev distance <= 10 km", [("development.dev_distance_km", "<=", 10.0)]),
        ("within 10 km of development", [("development.dev_distance_km", "<=", 10.0)]),
        ("slope under 3 degrees", [("terrain.slope_p90_deg", "<=", 3.0)]),
        ("south fraction at least 0.3", [("terrain.south_fraction", ">=", 0.3)]),
        ("eastern Colorado preset", []),
        ("top 5 by similarity to Comanche Solar", []),
    ],
)
def test_parse_constraint(text: str, parsed: list) -> None:
    assert parse_constraint(text) == parsed


# ---------------------------------------------------------------- through the agent


def scripted(bad_times: int):
    """resolve -> rank -> answer; the first bad_times answers carry an invented number."""

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        from tests.test_agent_offline import content, tool_returns

        returns = tool_returns(messages)
        if not returns:
            return ModelResponse(
                parts=[ToolCallPart("resolve_area", {"q": {"kind": "region", "name": "eastern Colorado"}})]
            )
        if len(returns) == 1:
            r = {"cell_set_id": content(returns[0])["cell_set_id"], "weights": {"flatness": 1.0}, "limit": 3}
            return ModelResponse(parts=[ToolCallPart("rank_cells", {"r": r})])
        ranked = content(returns[1])
        answers = sum(
            1
            for m in messages
            for p in m.parts
            if isinstance(p, ToolCallPart) and p.tool_name == info.output_tools[0].name
        )
        data = good_answer(ranked)
        if answers < bad_times:
            data["candidates"][0]["reasoning"] = "7.5 km from a town."
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, data)])

    return model


async def test_the_agent_retries_once_and_accepts_the_fixed_answer(store: Store, capfire) -> None:
    run = await run_scout("flat land in eastern Colorado", store, model=FunctionModel(scripted(bad_times=1)))
    assert len(run.answer.candidates) == 3
    (span,) = [s for s in capfire.exporter.exported_spans_as_dict() if s["name"] == "scout run"]
    assert span["attributes"]["validator_retries"] == 1
    assert "validator_trimmed" not in span["attributes"]


async def test_the_agent_trims_after_a_second_bad_answer_and_marks_the_trace(store: Store, capfire) -> None:
    run = await run_scout("flat land in eastern Colorado", store, model=FunctionModel(scripted(bad_times=2)))
    assert [c.cell_id for c in run.answer.candidates] == ["436U_895L", "450U_899L"]
    (span,) = [s for s in capfire.exporter.exported_spans_as_dict() if s["name"] == "scout run"]
    assert span["attributes"]["validator_retries"] == 1
    assert span["attributes"]["validator_trimmed"] == '["436U_892L"]'


async def test_the_agent_returns_no_candidates_for_another_state(store: Store, capfire) -> None:
    # The scripted model screens a Colorado area every time; the question's state reaches the validator
    run = await run_scout("Find flat land near Cheyenne, Wyoming", store, model=FunctionModel(scripted(bad_times=0)))
    assert run.answer.candidates == []
    (span,) = [s for s in capfire.exporter.exported_spans_as_dict() if s["name"] == "scout run"]
    assert span["attributes"]["validator_retries"] == 1
