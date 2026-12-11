"""The HTTP API (SPEC.md, API Contract): POST /scout, GET /cells/{cell_id}, /cells.geojson, /examples and /health.

create_app() builds the app over one store, opened once. Tests pass the fixture store and a FunctionModel; in
production the model comes from SITESCOUT_MODEL and its thinking level from SITESCOUT_THINKING. Only /scout
calls the model. Rate limits, access keys and the daily spend cap (401, 429, 503 daily_cap_reached) arrive with
limits.py in Task 20.

`make dev` serves serve() with uvicorn's factory mode: serve() configures Logfire and opens the store at
SITESCOUT_DATA_DIR, or the repo's data/.
"""

import json
import os
from functools import cache
from pathlib import Path
from typing import Any, Literal

import logfire
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from pydantic_ai.exceptions import ModelAPIError
from pydantic_ai.models import Model

from sitescout.agent import BudgetExceeded, model_id, run_scout
from sitescout.geo import polygon_from_wkb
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
    """The body of a 502 or 503: what stopped the run, and what it had done by then."""

    error: Literal["budget_exceeded", "provider_error"]
    reason: str | None = None  # for budget_exceeded: requests, tokens, cost or wall_time
    message: str
    steps: list[Step] = []
    usage: Usage | None = None


class Example(BaseModel):
    question: str
    response: ScoutResponse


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


def create_app(
    store: Store | None = None,
    data_dir: Path = DATA_DIR,
    model: Model | str | None = None,
    thinking: str | None = None,
) -> FastAPI:
    store = store or Store(data_dir)
    manifest = json.loads((store.data_dir / "manifest.json").read_text())
    sources = data_sources(manifest)
    examples = load_examples(store.data_dir / EXAMPLES_FILE)

    app = FastAPI(title="sitescout", summary="First-pass desk screening for utility-scale solar in Colorado.")
    logfire.instrument_fastapi(app)

    def model_name() -> str | None:
        m = model or os.environ.get("SITESCOUT_MODEL")
        return model_id(m) if m else None

    @app.post(
        "/scout",
        response_model=ScoutResponse,
        responses={502: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
    )
    async def scout(request: ScoutRequest) -> ScoutResponse | JSONResponse:
        """Answer one question with ranked candidate cells."""
        for attempt in range(1, PROVIDER_ATTEMPTS + 1):
            try:
                run = await run_scout(request.question, store, model=model, thinking=thinking)
                break
            except BudgetExceeded as e:
                body = ErrorResponse(
                    error="budget_exceeded",
                    reason=e.reason,
                    message=f"The question stopped at its {e.reason} cap before an answer was ready.",
                    steps=e.steps,
                    usage=e.usage,
                )
                return JSONResponse(status_code=503, content=body.model_dump(mode="json"))
            except ModelAPIError as e:
                # The provider's message stays out of the response; the span keeps its type
                logfire.warn("model provider failed", attempt=attempt, error_type=type(e).__name__)
                if attempt == PROVIDER_ATTEMPTS:
                    body = ErrorResponse(
                        error="provider_error",
                        message="The model provider failed twice in a row. Try again shortly, or open an example.",
                    )
                    return JSONResponse(status_code=502, content=body.model_dump(mode="json"))
        return ScoutResponse(answer=run.answer, steps=run.steps, usage=run.usage, data=sources, trace_id=run.trace_id)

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
    """The app as deployed and as make dev runs it: traced to Logfire, over SITESCOUT_DATA_DIR or data/."""
    from sitescout.observability import configure

    configure()
    return create_app(data_dir=Path(os.environ.get("SITESCOUT_DATA_DIR") or DATA_DIR))
