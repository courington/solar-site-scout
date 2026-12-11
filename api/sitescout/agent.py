"""The sitescout agent (SPEC.md, Agent and Tools; Model and Cost; Observability).

run_scout() answers one question: it runs the agent over the store's tools under the per-query hard caps
(UsageLimits for requests, tokens and cost; a wall-time timeout), records each tool call as a Step, and
traces the run in one "scout run" span. The model writes an AgentAnswer (cell ids and reasoning); the run's
SiteScoutAnswer attaches each candidate's stored evidence and rank score. The model comes from SITESCOUT_MODEL
and its thinking level from SITESCOUT_THINKING, unless the caller passes them.
"""

import asyncio
import json
import os
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

import logfire
from pydantic import BaseModel
from pydantic_ai import Agent, ModelRetry, RunContext
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings
from pydantic_ai.toolsets import WrapperToolset
from pydantic_ai.toolsets.abstract import ToolsetTool
from pydantic_ai.usage import UsageLimits

from sitescout import thresholds as t
from sitescout.models import (
    SCREENING_CAVEAT,
    AgentAnswer,
    CellSetSummary,
    DistanceResult,
    RankResult,
    SimilarityResult,
    SiteScoutAnswer,
    Step,
    Usage,
)
from sitescout.store import Store
from sitescout.tools import ScoutDeps, scout_tools
from sitescout.validator import build_answer, validate_output

SYSTEM_PROMPT = f"""\
You are sitescout. You do first-pass desk screening for utility-scale solar in Colorado: you turn a plain-English \
question into ranked candidate grid cells, each about 10 km across, using only the tools. This is screening, not \
siting.

Scope
- V1 covers Colorado only: latitude {t.CO_MIN_LAT} to {t.CO_MAX_LAT}, longitude {t.CO_MIN_LON} to {t.CO_MAX_LON}. \
For a place outside Colorado, call no tools; answer with zero candidates, a summary saying V1 covers Colorado only, \
and the place under not_evaluated. A place named with another state is outside Colorado, even \
when a Colorado county or town has the same name. Don't screen a nearby or same-named Colorado area instead; you \
may suggest one in the summary. A tool error naming one of those bounds means the point is outside Colorado.
- The data covers terrain, distance to nighttime light, vegetation and image similarity. Anything else the question \
asks about (grid interconnection, land ownership, zoning, irradiance, wildlife) goes under not_evaluated.

Workflow
- Tools pass cell sets by reference. Start with resolve_area, which returns a cell_set_id. Pass each new \
cell_set_id to the next tool: filter_terrain, filter_vegetation, filter_development, and find_similar when the \
question names a reference. Finish with rank_cells, which returns at most {t.MAX_CANDIDATES} cells with evidence.
- Use the user's limits when they give them. Otherwise the defaults: "flat" is slope p90 at or under \
{t.FLAT_MAX_DEG} degrees with flat fraction at least {t.FLAT_MIN_FRACTION}; "unforested" is dense vegetation \
fraction at or under {t.UNFORESTED_MAX_DENSE_FRACTION}.
- If a filter leaves 0 cells, say so. You may relax one limit once and must report the relaxed value in \
interpretation.constraints.
- Rank with weights that match what the user asked for; weight similarity only on a set from find_similar.

Numbers and ids
- Never compute, estimate or invent a number, cell_id or data source. Every number you write comes from a tool \
result.
- A candidate is a cell_id that rank_cells or describe_cells returned, with your reasoning. The server attaches \
its score and evidence, so don't repeat them.
- In reasoning, quote only numbers that appear in that candidate's evidence.
- A score is a relative rank score; report it with its terms, never as a probability or a percentage chance.
- For anything under not_evaluated, say only that V1 has no data on it. Don't describe any cell as having or \
lacking it (no "outside the floodplain", no capacity in MW), and write no figures for it, not even one from the \
question.

Wording
- Call every result a candidate. Never write "buildable", "permitted", "guaranteed", "connectable" or \
"engineering-grade", not even to say what isn't known, and avoid "suitable" and "suitability" altogether.
- Nighttime light is a proxy for development (towns, roads, industry), not grid capacity or load.
- Say "dense vegetation", never "forest": NDVI can't tell forest from irrigated fields or green pasture.
- When a candidate's imagery is winter or it has snow_risk, say snow may hide vegetation there.
- A find_similar search finds land that looks like the area around the reference, not land with solar panels.

Answer
- interpretation: the area; each limit a filter tool applied, as one constraint copied from its applied text (for \
example "slope_p90_deg <= 5.0", "dev_distance_km <= 10.0"); and what wasn't evaluated. A rank weight is not a \
constraint: don't list one, and never list a limit no filter applied.
- Each answer is checked against the tools' results and the store. If it comes back with reasons, fix exactly \
those and answer again.
- caveats must include this sentence exactly: "{SCREENING_CAVEAT}"
"""


@dataclass
class StepRecorder(WrapperToolset[ScoutDeps]):
    """Records each tool call as a Step on the run's deps: name, input, result count and milliseconds."""

    async def call_tool(
        self, name: str, tool_args: dict[str, Any], ctx: RunContext[ScoutDeps], tool: ToolsetTool[ScoutDeps]
    ) -> Any:
        start = time.perf_counter()
        try:
            result = await super().call_tool(name, tool_args, ctx, tool)
        except ModelRetry as e:
            ctx.deps.steps.append(
                Step(tool=name, input=step_input(tool_args), result_count=None, ms=ms(start), error=str(e))
            )
            raise
        ctx.deps.steps.append(
            Step(tool=name, input=step_input(tool_args), result_count=result_count(result), ms=ms(start))
        )
        return result


def ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


def step_input(tool_args: dict[str, Any]) -> dict[str, Any]:
    """Each tool takes one model argument; a step shows that model's fields as the model sent them."""
    if len(tool_args) == 1:
        (arg,) = tool_args.values()
        if isinstance(arg, BaseModel):
            return arg.model_dump(mode="json", exclude_unset=True)
    return {k: v.model_dump(mode="json") if isinstance(v, BaseModel) else v for k, v in tool_args.items()}


def result_count(result: Any) -> int | None:
    if isinstance(result, CellSetSummary):
        return result.count
    if isinstance(result, SimilarityResult | RankResult):
        return len(result.cells)
    if isinstance(result, DistanceResult):
        return None
    if isinstance(result, list):
        return len(result)
    return None


scout_agent = Agent(
    output_type=AgentAnswer,
    deps_type=ScoutDeps,
    toolsets=[StepRecorder(scout_tools)],
    instructions=SYSTEM_PROMPT,
    name="sitescout",
    # The validator's one retry, plus one for an answer that doesn't fit the schema (SPEC.md, output validator)
    retries={"output": 2},
    # Cache the stable prefix (instructions and tool schemas) and the growing history: every request resends them
    model_settings=ModelSettings(cache=True),
)
scout_agent.output_validator(validate_output)


THINKING_LEVELS = ("off", "minimal", "low", "medium", "high")


def thinking_settings(level: str | None) -> ModelSettings | None:
    """The run's thinking setting: a level from THINKING_LEVELS, or None for the model's default."""
    if level is None or level == "":
        return None
    if level not in THINKING_LEVELS:
        raise ValueError(f"SITESCOUT_THINKING must be one of {', '.join(THINKING_LEVELS)}, not {level!r}.")
    return ModelSettings(thinking=False if level == "off" else level)


def usage_limits() -> UsageLimits:
    """The per-query hard caps (SPEC.md, Model and Cost)."""
    return UsageLimits(
        request_limit=t.MAX_MODEL_REQUESTS,
        total_tokens_limit=t.MAX_TOTAL_TOKENS,
        cost_limit=Decimal(str(t.MAX_COST_USD)),
    )


class BudgetExceeded(Exception):
    """A run stopped at a hard cap. The API answers 503 budget_exceeded; the run still counts toward spend."""

    def __init__(self, reason: str, steps: list[Step], usage: Usage) -> None:
        super().__init__(f"run stopped at its {reason} cap")
        self.reason = reason  # "requests", "tokens", "cost" or "wall_time"
        self.steps = steps
        self.usage = usage


@dataclass
class ScoutRun:
    answer: SiteScoutAnswer
    steps: list[Step]
    usage: Usage
    trace_id: str
    validator_retries: int = 0
    validator_trimmed: list[str] = field(default_factory=list)


def model_id(model: Model | str) -> str:
    return model if isinstance(model, str) else f"{model.system}:{model.model_name}"


def cost_usd(messages: list[ModelMessage]) -> float | None:
    """The run's cost from Pydantic AI's price data; None when any response's model has no published price."""
    total = Decimal(0)
    for m in messages:
        if isinstance(m, ModelResponse):
            try:
                total += m.cost().total_price
            except LookupError:
                return None
    return float(total)


def limit_reason(e: UsageLimitExceeded) -> str:
    text = str(e)
    if "request" in text:
        return "requests"
    if "cost" in text:
        return "cost"
    return "tokens"


async def run_scout(
    question: str,
    store: Store,
    model: Model | str | None = None,
    limits: UsageLimits | None = None,
    wall_seconds: float = t.MAX_WALL_SECONDS,
    thinking: str | None = None,
) -> ScoutRun:
    """Answer one question. Raises BudgetExceeded when a hard cap stops the run."""
    model = model or os.environ.get("SITESCOUT_MODEL")
    thinking = thinking or os.environ.get("SITESCOUT_THINKING") or None
    settings = thinking_settings(thinking)
    if not model:
        raise RuntimeError("SITESCOUT_MODEL is not set; give a Pydantic AI model id such as 'anthropic:<model>'.")
    deps = ScoutDeps(store=store, question=question)
    name = model_id(model)
    start = time.perf_counter()
    run = None
    with logfire.span("scout run", model=name, thinking=thinking or "default", question_length=len(question)) as span:

        def usage() -> Usage:
            u = run.usage if run is not None else None
            messages = run.all_messages() if run is not None else []
            return Usage(
                model=name,
                requests=u.requests if u else 0,
                input_tokens=u.input_tokens if u else 0,
                output_tokens=u.output_tokens if u else 0,
                cost_usd=cost_usd(messages),
                latency_ms=ms(start),
            )

        def finish(u: Usage, reason: str | None) -> None:
            span.set_attribute("requests", u.requests)
            span.set_attribute("input_tokens", u.input_tokens)
            span.set_attribute("output_tokens", u.output_tokens)
            if u.cost_usd is not None:
                span.set_attribute("cost_usd", u.cost_usd)
            span.set_attribute(
                "cell_set_sizes", json.dumps([s.result_count for s in deps.steps if s.result_count is not None])
            )
            span.set_attribute("validator_retries", deps.validator_retries)
            if deps.validator_trimmed:
                span.set_attribute("validator_trimmed", json.dumps(deps.validator_trimmed))
            span.set_attribute("budget_exceeded", reason is not None)
            if reason is not None:
                span.set_attribute("budget_reason", reason)

        try:
            async with asyncio.timeout(wall_seconds):
                async with scout_agent.iter(
                    question, deps=deps, model=model, usage_limits=limits or usage_limits(), model_settings=settings
                ) as run:
                    async for _ in run:
                        pass
        except UsageLimitExceeded as e:
            u = usage()
            finish(u, limit_reason(e))
            raise BudgetExceeded(limit_reason(e), deps.steps, u) from e
        except TimeoutError as e:
            u = usage()
            finish(u, "wall_time")
            raise BudgetExceeded("wall_time", deps.steps, u) from e
        u = usage()
        finish(u, None)
        trace_id = format(span.get_span_context().trace_id, "032x")
    return ScoutRun(
        answer=build_answer(deps, run.result.output),
        steps=deps.steps,
        usage=u,
        trace_id=trace_id,
        validator_retries=deps.validator_retries,
        validator_trimmed=deps.validator_trimmed,
    )
