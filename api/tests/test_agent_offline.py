"""The agent offline: FunctionModel scripts whole runs over the fixture store, so no provider key is needed.

Fixture: eastern Colorado is Lincoln + Weld (10 cells); see tests/test_tools.py for the values.
"""

import asyncio
import json
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import UsageLimits

from sitescout import thresholds
from sitescout.agent import (
    SYSTEM_PROMPT,
    BudgetExceeded,
    StepRecorder,
    run_scout,
    scout_agent,
    thinking_settings,
    usage_limits,
)
from sitescout.models import SCREENING_CAVEAT, SiteScoutAnswer
from sitescout.store import Store
from tests.fixtures.build_fixture_store import STORE_DIR

pytestmark = [
    pytest.mark.anyio,
    # FunctionModel has no price, so the cost cap can't be enforced in these runs; Pydantic AI warns about that
    pytest.mark.filterwarnings("ignore::pydantic_ai.usage.CostNotFoundWarning"),
]

QUESTION = "Find flat land within 10 km of development in eastern Colorado"


@pytest.fixture(scope="module")
def store() -> Store:
    return Store(STORE_DIR)


def tool_returns(messages: list[ModelMessage]) -> list[ToolReturnPart]:
    return [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]


def content(part: ToolReturnPart) -> Any:
    """A tool's return value as the model sees it: plain JSON."""
    return json.loads(part.model_response_str())


def answer_from(ranked: dict[str, Any]) -> dict[str, Any]:
    """A final answer built only from rank_cells' result, as a well-behaved model would write it."""
    return {
        "interpretation": {
            "area": "eastern Colorado preset",
            "constraints": ["slope_p90_deg <= 5.0 and flat_fraction >= 0.6", "dev_distance_km <= 10.0"],
            "not_evaluated": ["grid interconnection capacity: not in V1 data"],
        },
        "candidates": [
            {
                "cell_id": c["evidence"]["cell_id"],
                "reasoning": f"Flat fraction {c['evidence']['terrain']['flat_fraction']}.",
            }
            for c in ranked["cells"]
        ],
        "summary": f"{len(ranked['cells'])} candidate cells in eastern Colorado.",
        "caveats": [SCREENING_CAVEAT],
    }


def scripted(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """area -> terrain -> development -> rank -> answer, each step reading the cell_set_id it was given."""
    returns = tool_returns(messages)
    step = len(returns)
    last = content(returns[-1]) if returns else None
    if step == 0:
        return ModelResponse(
            parts=[ToolCallPart("resolve_area", {"q": {"kind": "region", "name": "eastern Colorado"}})]
        )
    if step == 1:
        return ModelResponse(parts=[ToolCallPart("filter_terrain", {"f": {"cell_set_id": last["cell_set_id"]}})])
    if step == 2:
        f = {"cell_set_id": last["cell_set_id"], "max_distance_km": 10.0}
        return ModelResponse(parts=[ToolCallPart("filter_development", {"f": f})])
    if step == 3:
        r = {"cell_set_id": last["cell_set_id"], "weights": {"flatness": 1.0, "near_development": 0.5}, "limit": 3}
        return ModelResponse(parts=[ToolCallPart("rank_cells", {"r": r})])
    return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, answer_from(last))])


# ---------------------------------------------------------------- a full run


async def test_scripted_run_returns_an_answer_steps_and_usage(store: Store) -> None:
    run = await run_scout(QUESTION, store, model=FunctionModel(scripted, model_name="scripted"))
    assert isinstance(run.answer, SiteScoutAnswer)
    # 8 cells pass the default terrain limits, 6 of them within 10 km; 450U_901L is flat (0.88) and 1.5 km out
    assert [c.cell_id for c in run.answer.candidates] == ["450U_901L", "436U_895L", "436U_893L"]
    assert [s.tool for s in run.steps] == ["resolve_area", "filter_terrain", "filter_development", "rank_cells"]
    assert [s.result_count for s in run.steps] == [10, 8, 6, 3]
    assert run.steps[0].input == {"kind": "region", "name": "eastern Colorado"}
    assert all(s.ms >= 0 and s.error is None for s in run.steps)
    u = run.usage
    assert u.model == "function:scripted" or u.model.endswith("scripted")
    assert u.requests == 5
    assert u.input_tokens > 0 and u.output_tokens > 0
    assert u.cost_usd is None  # no price for a FunctionModel
    assert u.latency_ms >= 0
    assert len(run.trace_id) == 32


async def test_a_tool_retry_is_a_step_with_the_message(store: Store) -> None:
    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls = [p for m in messages for p in m.parts if isinstance(p, ToolCallPart)]
        if not calls:
            return ModelResponse(parts=[ToolCallPart("resolve_area", {"q": {"kind": "colorado"}})])
        if len(calls) == 1:
            r = {"cell_set_id": "s1", "weights": {"similarity": 1.0}}
            return ModelResponse(parts=[ToolCallPart("rank_cells", {"r": r})])
        if len(calls) == 2:
            r = {"cell_set_id": "s1", "weights": {"flatness": 1.0}, "limit": 1}
            return ModelResponse(parts=[ToolCallPart("rank_cells", {"r": r})])
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, answer_from(content(tool_returns(messages)[-1])))]
        )

    run = await run_scout(QUESTION, store, model=FunctionModel(model))
    retried = run.steps[1]
    assert retried.tool == "rank_cells" and retried.result_count is None
    assert "find_similar" in retried.error
    assert run.steps[2].result_count == 1 and run.steps[2].error is None


async def test_an_out_of_state_question_needs_no_tools(store: Store) -> None:
    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        answer = {
            "interpretation": {"area": "Utah", "constraints": [], "not_evaluated": ["Utah: V1 covers Colorado only"]},
            "candidates": [],
            "summary": "V1 covers Colorado only.",
            "caveats": [SCREENING_CAVEAT],
        }
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, answer)])

    run = await run_scout("Flat land near Moab, Utah?", store, model=FunctionModel(model))
    assert run.answer.candidates == [] and run.steps == [] and run.usage.requests == 1


# ---------------------------------------------------------------- budgets


def test_usage_limits_are_the_hard_caps() -> None:
    limits = usage_limits()
    assert limits.request_limit == thresholds.MAX_MODEL_REQUESTS == 10
    assert limits.total_tokens_limit == thresholds.MAX_TOTAL_TOKENS
    assert float(limits.cost_limit) == thresholds.MAX_COST_USD


def test_the_agent_caches_the_prompt_prefix() -> None:
    # Pydantic AI resolves cache and thinking before the model sees them, so check the settings, not the requests
    assert scout_agent.model_settings == {"cache": True}


@pytest.mark.parametrize(
    ("level", "env", "expected"),
    [
        (None, None, None),
        ("low", None, "low"),
        ("off", None, False),
        (None, "minimal", "minimal"),
        ("high", "minimal", "high"),
    ],
)
async def test_the_run_passes_the_thinking_level(
    store: Store, monkeypatch: pytest.MonkeyPatch, level: str | None, env: str | None, expected: object
) -> None:
    seen = []
    real_iter = scout_agent.iter

    def spy(*args, **kwargs):
        seen.append(kwargs.get("model_settings"))
        return real_iter(*args, **kwargs)

    monkeypatch.setattr(scout_agent, "iter", spy)
    if env is None:
        monkeypatch.delenv("SITESCOUT_THINKING", raising=False)
    else:
        monkeypatch.setenv("SITESCOUT_THINKING", env)
    await run_scout(QUESTION, store, model=FunctionModel(scripted), thinking=level)
    assert seen == [None if expected is None else {"thinking": expected}]


def test_an_unknown_thinking_level_is_a_clear_error() -> None:
    with pytest.raises(ValueError, match="SITESCOUT_THINKING"):
        thinking_settings("lots")


async def test_a_runaway_loop_stops_at_10_requests(store: Store) -> None:
    def loop(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart("resolve_area", {"q": {"kind": "colorado"}})])

    with pytest.raises(BudgetExceeded) as e:
        await run_scout(QUESTION, store, model=FunctionModel(loop))
    assert e.value.reason == "requests"
    assert e.value.usage.requests == 10
    assert len(e.value.steps) == 10


async def test_a_token_cap_stops_the_run(store: Store) -> None:
    with pytest.raises(BudgetExceeded) as e:
        await run_scout(
            QUESTION, store, model=FunctionModel(scripted), limits=UsageLimits(request_limit=10, total_tokens_limit=50)
        )
    assert e.value.reason == "tokens"


async def test_a_slow_run_stops_at_the_wall_time(store: Store) -> None:
    async def slow(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        await asyncio.sleep(1)
        return ModelResponse(parts=[ToolCallPart("resolve_area", {"q": {"kind": "colorado"}})])

    with pytest.raises(BudgetExceeded) as e:
        await run_scout(QUESTION, store, model=FunctionModel(slow), wall_seconds=0.05)
    assert e.value.reason == "wall_time"


async def test_no_model_configured_is_a_clear_error(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SITESCOUT_MODEL", raising=False)
    with pytest.raises(RuntimeError, match="SITESCOUT_MODEL"):
        await run_scout(QUESTION, store)


# ---------------------------------------------------------------- the prompt and the agent


def test_system_prompt_frames_screening_and_colorado() -> None:
    for text in (
        SCREENING_CAVEAT,
        "candidate",
        "Colorado only",
        f"{thresholds.CO_MIN_LAT}",
        f"{thresholds.CO_MAX_LAT}",
        f"{thresholds.CO_MIN_LON}",
        f"{thresholds.CO_MAX_LON}",
        "cell_set_id",
        "rank_cells",
        "not grid capacity",
        "dense vegetation",
    ):
        assert text in SYSTEM_PROMPT, text


def test_every_tool_is_registered_through_the_step_recorder() -> None:
    (recorder,) = [ts for ts in scout_agent.toolsets if isinstance(ts, StepRecorder)]
    assert set(recorder.wrapped.tools) == {
        "resolve_area",
        "filter_terrain",
        "filter_vegetation",
        "filter_development",
        "find_similar",
        "measure_distance",
        "describe_cells",
        "rank_cells",
    }


# ---------------------------------------------------------------- tracing


async def test_spans_for_the_run_and_each_tool(store: Store, capfire) -> None:
    from sitescout.observability import instrument

    instrument()
    run = await run_scout(QUESTION, store, model=FunctionModel(scripted, model_name="scripted"))
    spans = capfire.exporter.exported_spans_as_dict()
    by_name: dict[str, list[dict]] = {}
    for s in spans:
        by_name.setdefault(s["name"], []).append(s)

    (scout,) = by_name["scout run"]
    a = scout["attributes"]
    assert a["model"].endswith("scripted")
    assert a["question_length"] == len(QUESTION)
    assert a["requests"] == 5
    assert a["input_tokens"] == run.usage.input_tokens and a["output_tokens"] == run.usage.output_tokens
    assert json.loads(a["cell_set_sizes"]) == [10, 8, 6, 3]
    assert a["validator_retries"] == 0
    assert a["budget_exceeded"] is False
    assert "cost_usd" not in a  # unknown for a FunctionModel; never logged as 0

    assert len(by_name["invoke_agent sitescout"]) == 1
    tools = [s["attributes"]["gen_ai.tool.name"] for s in spans if s["name"].startswith("execute_tool ")]
    assert tools == ["resolve_area", "filter_terrain", "filter_development", "rank_cells"]
    assert by_name.get("duckdb query"), "store queries are traced"
    assert format(scout["context"]["trace_id"], "032x") == run.trace_id


async def test_a_budget_stop_is_traced(store: Store, capfire) -> None:
    def loop(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart("resolve_area", {"q": {"kind": "colorado"}})])

    with pytest.raises(BudgetExceeded):
        await run_scout(QUESTION, store, model=FunctionModel(loop))
    (scout,) = [s for s in capfire.exporter.exported_spans_as_dict() if s["name"] == "scout run"]
    assert scout["attributes"]["budget_exceeded"] is True
    assert scout["attributes"]["budget_reason"] == "requests"
