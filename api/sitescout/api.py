"""The HTTP API (SPEC.md, API Contract): POST /scout, GET /cells/{cell_id}, /cells.geojson, /examples and /health.

create_app() builds the app over one store, opened once. Tests pass the fixture store and a FunctionModel; in
production the model comes from SITESCOUT_MODEL and its thinking level from SITESCOUT_THINKING. Only /scout
calls the model, and only after limits.py admits the question (401, 429, 503 daily_cap_reached); each run is then
logged to scout_runs.

serve() is the deployed app: it configures Logfire, opens the store at SITESCOUT_DATA_DIR or the repo's data/, and
refuses to start without spend control. dev() is what `make dev` runs: the same, with spend control only when
Supabase is configured.

CORS is off unless SITESCOUT_CORS_ORIGINS names the page's origins (the Railway site, Task 26). Local runs need none:
Vite passes the API paths to the backend, so the page calls its own origin.
"""

import json
import os
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Literal

import logfire
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from opentelemetry import trace
from pydantic import BaseModel, Field
from pydantic_ai.exceptions import ModelAPIError, UnexpectedModelBehavior
from pydantic_ai.models import Model

from sitescout.agent import BudgetExceeded, model_id, run_scout
from sitescout.geo import polygon_from_wkb
from sitescout.limits import LimitError, Limits, RunStatus, limits_from_env
from sitescout.models import CellEvidence, SiteScoutAnswer, Step, Usage
from sitescout.store import Store
from sitescout.tools import evidence

# ---------------------------------------------------------------- the API's models
# Here, not in models.py: models.py is one of the eval gate's files (evals/run.py GATED_FILES), and these don't
# change what the agent does.


class ScoutRequest(BaseModel):
    question: str = Field(min_length=10, max_length=500)


class DataSources(BaseModel):
    """The store's sources, from manifest.json: each dataset at its revision, and the nighttime-light years."""

    dem: str  # "Core-DEM@<revision>"
    viirs_years: str  # the first and last year, joined by an en dash
    s2l2a: str
    siglip: str


class ScoutResponse(BaseModel):
    """What POST /scout returns, and what /examples stores. Frozen in Task 19 for the web tasks."""

    answer: SiteScoutAnswer
    steps: list[Step]
    usage: Usage
    data: DataSources
    cached: bool = False  # true for a stored example answer
    trace_id: str | None = None


class GeoJSONPolygon(BaseModel):
    type: Literal["Polygon"] = "Polygon"
    coordinates: list[list[tuple[float, float]]]  # rings of [lon, lat]


class CellResponse(CellEvidence):
    """GET /cells/{cell_id}: the cell's evidence and its footprint."""

    footprint: GeoJSONPolygon


class ErrorResponse(BaseModel):
    """The body of a 401, 429, 502 or 503: why there's no answer, and for a run that stopped, what it had done."""

    error: Literal[
        "budget_exceeded",  # 503: the run hit a per-query cap
        "provider_error",  # 502: the model provider failed twice
        "model_error",  # 502: the model's output or tool calls failed Pydantic AI's retries
        "invalid_access_key",  # 401: malformed, unknown or expired
        "rate_limited",  # 429, with Retry-After
        "daily_cap_reached",  # 503, with Retry-After (the next UTC midnight)
        "limits_unavailable",  # 503: the usage store couldn't be reached, so live questions wait
    ]
    reason: str | None = None  # for budget_exceeded: requests, tokens, cost or wall_time
    message: str
    steps: list[Step] = []
    usage: Usage | None = None


class Example(BaseModel):
    question: str
    response: ScoutResponse


@dataclass(frozen=True)
class Outcome:
    """What scout_runs records about a run: its status, and its usage when the run got far enough to have one."""

    status: RunStatus
    usage: Usage | None = None


def error(status: int, body: ErrorResponse) -> JSONResponse:
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"))


def current_trace_id() -> str | None:
    context = trace.get_current_span().get_span_context()
    return format(context.trace_id, "032x") if context.is_valid else None


DATA_DIR = Path(__file__).resolve().parents[2] / "data"
EXAMPLES_FILE = "examples.json"  # in the store directory, written by make examples (Task 21); git-ignored
# SPEC.md, API Contract: 502 when the model provider fails after one retry
PROVIDER_ATTEMPTS = 2


def data_sources(manifest: dict[str, Any]) -> DataSources:
    """The response's data field: each Major TOM dataset at its revision, and the nighttime-light years."""
    sources = manifest.get("sources", {})

    def at(name: str) -> str:
        revision = sources.get(f"Major-TOM/{name}")
        return f"{name}@{revision}" if revision else name

    years = sorted(int(y) for y in manifest.get("years", {}).get("viirs", {}))
    return DataSources(
        dem=at("Core-DEM"),
        viirs_years=f"{years[0]}\u2013{years[-1]}" if years else "unknown",  # an en dash, as in SPEC.md
        s2l2a=at("Core-S2L2A"),
        siglip=at("Core-S2RGB-SigLIP"),
    )


def footprint(wkb: bytes) -> GeoJSONPolygon:
    return GeoJSONPolygon(coordinates=polygon_from_wkb(wkb))


def load_examples(path: Path) -> list[Example]:
    """The stored example answers, each marked cached; none until make examples has written the file."""
    if not path.exists():
        return []
    examples = [Example.model_validate(e) for e in json.loads(path.read_text())]
    return [e.model_copy(update={"response": e.response.model_copy(update={"cached": True})}) for e in examples]


# An origin as a browser sends it: scheme and host, an optional port, no path. No wildcards.
ORIGIN_PATTERN = re.compile(r"https?://[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:\d{1,5})?")


def cors_origins(value: str | None) -> list[str]:
    """The origins in a comma-separated SITESCOUT_CORS_ORIGINS. A malformed one stops startup rather than being skipped."""
    origins = [o.strip().rstrip("/").lower() for o in (value or "").split(",") if o.strip()]
    for origin in origins:
        if not ORIGIN_PATTERN.fullmatch(origin):
            raise ValueError(f"SITESCOUT_CORS_ORIGINS: {origin!r} isn't an origin like https://example.com")
    return origins


def add_cors(app: FastAPI, origins: Sequence[str]) -> None:
    """Let the page at these origins call the API. No cookies cross: the only credential is X-Access-Key."""
    if not origins:
        return
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Access-Key"],
        expose_headers=["Retry-After"],  # the page reads it to say when to ask again
        allow_credentials=False,
        max_age=600,
    )


def create_app(
    store: Store | None = None,
    data_dir: Path = DATA_DIR,
    model: Model | str | None = None,
    thinking: str | None = None,
    limits: Limits | None = None,
    origins: Sequence[str] = (),
) -> FastAPI:
    store = store or Store(data_dir)
    manifest = json.loads((store.data_dir / "manifest.json").read_text())
    sources = data_sources(manifest)
    examples = load_examples(store.data_dir / EXAMPLES_FILE)

    app = FastAPI(title="sitescout", summary="First-pass desk screening for utility-scale solar in Colorado.")
    logfire.instrument_fastapi(app)
    add_cors(app, origins)

    def model_name() -> str | None:
        m = model or os.environ.get("SITESCOUT_MODEL")
        return model_id(m) if m else None

    @app.post(
        "/scout",
        response_model=ScoutResponse,
        responses={status: {"model": ErrorResponse} for status in (401, 429, 502, 503)},
    )
    async def scout(body: ScoutRequest, request: Request) -> ScoutResponse | JSONResponse:
        """Answer one question with ranked candidate cells. Rate-limited; an X-Access-Key header raises the limit."""
        # The key is read from the request, not taken as an argument: endpoint arguments are recorded on the span
        admission = None
        if limits is not None:
            try:
                admission = await limits.admit(request)
            except LimitError as e:
                headers = {"Retry-After": str(e.retry_after)} if e.retry_after else None
                content = ErrorResponse(error=e.error, message=e.message).model_dump(mode="json")
                return JSONResponse(status_code=e.status, content=content, headers=headers)

        started = time.monotonic()
        response, outcome = await answer(body.question)
        if admission is not None:
            await limits.record(
                admission,
                body.question,
                model=outcome.usage.model if outcome.usage else (model_name() or "unknown"),
                cost_usd=outcome.usage.cost_usd if outcome.usage else None,
                latency_ms=outcome.usage.latency_ms if outcome.usage else round((time.monotonic() - started) * 1000),
                status=outcome.status,
                trace_id=current_trace_id(),
            )
        return response

    async def answer(question: str) -> tuple[ScoutResponse | JSONResponse, Outcome]:
        """Run the agent, retrying one provider failure; the response, and what to log about the run."""
        for attempt in range(1, PROVIDER_ATTEMPTS + 1):
            try:
                run = await run_scout(question, store, model=model, thinking=thinking)
                break
            except BudgetExceeded as e:
                body = ErrorResponse(
                    error="budget_exceeded",
                    reason=e.reason,
                    message=f"The question stopped at its {e.reason} cap before an answer was ready.",
                    steps=e.steps,
                    usage=e.usage,
                )
                return error(503, body), Outcome("budget_exceeded", e.usage)
            except ModelAPIError as e:
                # The provider's message stays out of the response; the span keeps its type
                logfire.warn("model provider failed", attempt=attempt, error_type=type(e).__name__)
                if attempt == PROVIDER_ATTEMPTS:
                    body = ErrorResponse(
                        error="provider_error",
                        message="The model provider failed twice in a row. Try again shortly, or open an example.",
                    )
                    return error(502, body), Outcome("provider_error")
            except UnexpectedModelBehavior as e:
                # Pydantic AI gave up on the model's output or tool calls after its retries
                logfire.warn("model output not accepted", error_type=type(e).__name__)
                body = ErrorResponse(
                    error="model_error",
                    message="The model didn't produce an answer that passed its checks. Try rewording the question.",
                )
                return error(502, body), Outcome("validator_failed")
        response = ScoutResponse(
            answer=run.answer, steps=run.steps, usage=run.usage, data=sources, trace_id=run.trace_id
        )
        return response, Outcome("ok", run.usage)

    @app.get("/cells.geojson")
    async def cells_geojson() -> JSONResponse:
        """Every cell's footprint and id, for the map's base layer."""
        return JSONResponse(content=cell_features(), headers={"Cache-Control": "public, max-age=86400"})

    @cache
    def cell_features() -> dict[str, Any]:
        return {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {"cell_id": cell_id},
                    "geometry": footprint(wkb).model_dump(mode="json"),
                }
                for cell_id, wkb in store.footprints().items()
            ],
        }

    @app.get("/cells/{cell_id}", responses={404: {"description": "No such Colorado cell"}})
    async def cell(cell_id: str) -> CellResponse:
        """One cell's evidence and footprint. No model call."""
        row = store.cell_rows([cell_id]).get(cell_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"No Colorado cell {cell_id!r}.")
        ev = evidence(store, row, None, None)
        return CellResponse(**ev.model_dump(), footprint=footprint(store.footprints([cell_id])[cell_id]))

    @app.get("/examples")
    async def get_examples() -> list[Example]:
        """The example questions with their stored answers (cached: true). No model call."""
        return examples

    @app.get("/health")
    async def health() -> dict[str, Any]:
        """The store's manifest and the model the API runs."""
        level = thinking or os.environ.get("SITESCOUT_THINKING") or "default"
        return {"status": "ok", "model": model_name(), "thinking": level, "data": sources, "manifest": manifest}

    return app


def serve() -> FastAPI:
    """The deployed app: traced to Logfire, over SITESCOUT_DATA_DIR or data/, with spend control required."""
    return _configured(limits_required=True)


def dev() -> FastAPI:
    """make dev's app: as serve(), but without spend control when Supabase isn't configured."""
    return _configured(limits_required=False)


def _configured(limits_required: bool) -> FastAPI:
    from sitescout.observability import configure

    configure()
    data_dir = Path(os.environ.get("SITESCOUT_DATA_DIR") or DATA_DIR)
    return create_app(
        data_dir=data_dir,
        limits=limits_from_env(required=limits_required),
        origins=cors_origins(os.environ.get("SITESCOUT_CORS_ORIGINS")),
    )
