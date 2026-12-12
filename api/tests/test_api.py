"""api.py: the endpoints, status codes and the frozen ScoutResponse contract (SPEC.md, API Contract).

Every test runs on the fixture store. /scout uses scripted FunctionModels; the other endpoints get a model that
fails the test if it is ever called.
"""

import json
import re
import shutil
from pathlib import Path
from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from sitescout.agent import model_id
from sitescout.api import PROVIDER_ATTEMPTS, ScoutResponse, cors_origins, create_app, data_sources
from sitescout.models import RankTerm
from sitescout.store import Store
from tests.fixtures.build_fixture_store import STORE_DIR
from tests.test_validator import scripted

pytestmark = pytest.mark.filterwarnings("ignore::pydantic_ai.usage.CostNotFoundWarning")

SPEC = Path(__file__).resolve().parents[2] / "SPEC.md"
QUESTION = "Flat land in eastern Colorado"


def no_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    raise AssertionError("this endpoint must not call the model")


def client(model: FunctionModel | None = None, store_dir: Path = STORE_DIR) -> TestClient:
    return TestClient(create_app(store=Store(store_dir), model=model or FunctionModel(no_model)))


# ---------------------------------------------------------------- validation and lookups


@pytest.mark.parametrize("question", ["x" * 9, "x" * 501, ""])
def test_a_question_outside_10_to_500_characters_gets_422(question: str) -> None:
    assert client().post("/scout", json={"question": question}).status_code == 422


def test_an_unknown_cell_gets_404() -> None:
    r = client().get("/cells/999U_999L")
    assert r.status_code == 404 and "999U_999L" in r.json()["detail"]


def test_a_cell_has_its_store_evidence_and_footprint() -> None:
    store = Store(STORE_DIR)
    r = client().get("/cells/436U_892L")
    assert r.status_code == 200
    body = r.json()
    row = store.cell_rows(["436U_892L"])["436U_892L"]
    assert body["cell_id"] == "436U_892L" and body["terrain"]["slope_p90_deg"] == row["slope_p90_deg"]
    assert body["footprint"]["type"] == "Polygon"
    ring = body["footprint"]["coordinates"][0]
    assert ring[0] == ring[-1] and len(ring) == 5
    lons, lats = [p[0] for p in ring], [p[1] for p in ring]
    assert min(lons) < row["lon"] < max(lons) and min(lats) < row["lat"] < max(lats)


def test_cells_geojson_has_every_cell() -> None:
    r = client().get("/cells.geojson")
    body = r.json()
    assert body["type"] == "FeatureCollection"
    ids = [f["properties"]["cell_id"] for f in body["features"]]
    assert ids == Store(STORE_DIR).all_cell_ids()
    assert {f["geometry"]["type"] for f in body["features"]} == {"Polygon"}
    assert "max-age" in r.headers["cache-control"]


def test_health_reports_the_model_and_manifest() -> None:
    model = FunctionModel(no_model)
    body = TestClient(create_app(store=Store(STORE_DIR), model=model)).get("/health").json()
    assert body["status"] == "ok" and body["model"] == model_id(model)
    assert body["manifest"] == json.loads((STORE_DIR / "manifest.json").read_text())


def test_the_app_starts_with_its_lifespan() -> None:
    # Entering the client runs startup, as a server does; logfire's FastAPI patch once broke there
    with TestClient(create_app(store=Store(STORE_DIR), model=FunctionModel(no_model))) as c:
        assert c.get("/health").status_code == 200


# ---------------------------------------------------------------- examples


def test_examples_are_empty_until_make_examples_writes_them() -> None:
    assert client().get("/examples").json() == []


def test_examples_are_served_cached_without_a_model_call(tmp_path: Path) -> None:
    store_dir = tmp_path / "store"
    shutil.copytree(STORE_DIR, store_dir)
    response = client(FunctionModel(scripted(bad_times=0))).post("/scout", json={"question": QUESTION}).json()
    (store_dir / "examples.json").write_text(json.dumps([{"question": QUESTION, "response": response}]))

    (example,) = client(store_dir=store_dir).get("/examples").json()
    assert example["question"] == QUESTION
    assert example["response"]["cached"] is True
    assert example["response"]["answer"] == response["answer"]


# ---------------------------------------------------------------- /scout


def spec_example() -> dict[str, Any]:
    """The abridged ScoutResponse JSON in SPEC.md's API Contract."""
    text = SPEC.read_text()
    block = re.search(r"Response \(`ScoutResponse`, abridged\):\n```json\n(.*?)\n```", text, re.S)
    assert block, "SPEC.md's ScoutResponse example moved"
    return json.loads(block.group(1))


def same_shape(spec: Any, actual: Any, path: str = "") -> list[str]:
    """Where actual's keys differ from the spec example's, recursing into objects and the first list item."""
    if isinstance(spec, dict):
        if not isinstance(actual, dict):
            return [f"{path}: expected an object"]
        if path.rsplit(".", 1)[-1] in MAPS:
            return []
        diffs = [f"{path}.{k}: missing" for k in spec if k not in actual]
        diffs += [f"{path}.{k}: not in the spec" for k in actual if k not in spec and k not in OPTIONAL]
        return diffs + [d for k in spec if k in actual for d in same_shape(spec[k], actual[k], f"{path}.{k}")]
    if isinstance(spec, list) and spec and isinstance(spec[0], dict):
        return same_shape(spec[0], actual[0], f"{path}[0]") if actual else []
    return []


OPTIONAL = {"error"}  # a step's retry message: present on every step, null unless the call failed
RANK_TERMS = set(get_args(RankTerm))
MAPS = {"terms"}  # objects whose keys vary by run: a candidate's terms are the ones its rank weights used


def test_a_scripted_run_matches_the_spec_example_shape() -> None:
    r = client(FunctionModel(scripted(bad_times=0))).post("/scout", json={"question": QUESTION})
    assert r.status_code == 200
    body = r.json()
    ScoutResponse.model_validate(body)
    assert same_shape(spec_example(), body) == []
    assert body["cached"] is False and re.fullmatch(r"[0-9a-f]{32}", body["trace_id"])
    assert [s["tool"] for s in body["steps"]] == ["resolve_area", "rank_cells"]
    assert [c["rank"] for c in body["answer"]["candidates"]] == [1, 2, 3]
    assert all(c["terms"] and set(c["terms"]) <= RANK_TERMS for c in body["answer"]["candidates"])
    assert body["data"] == data_sources(json.loads((STORE_DIR / "manifest.json").read_text())).model_dump()


def test_data_sources_name_each_revision_and_the_viirs_years() -> None:
    manifest = {
        "sources": {"Major-TOM/Core-DEM": "abc", "Major-TOM/Core-S2L2A": "def", "Major-TOM/Core-S2RGB-SigLIP": "ghi"},
        "years": {"viirs": {"2019": 3, "2016": 1, "2023": 2}},
    }
    d = data_sources(manifest)
    assert (d.dem, d.s2l2a, d.siglip, d.viirs_years) == (
        "Core-DEM@abc",
        "Core-S2L2A@def",
        "Core-S2RGB-SigLIP@ghi",
        "2016\u20132023",
    )


def test_a_run_stopped_at_a_cap_gets_503_with_its_steps() -> None:
    def loops(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(
            parts=[ToolCallPart("resolve_area", {"q": {"kind": "region", "name": "eastern Colorado"}})]
        )

    r = client(FunctionModel(loops)).post("/scout", json={"question": QUESTION})
    assert r.status_code == 503
    body = r.json()
    assert body["error"] == "budget_exceeded" and body["reason"] == "requests"
    assert body["steps"] and body["usage"]["requests"] > 0


def failing_then(succeed_after: int) -> tuple[FunctionModel, list[int]]:
    """A scripted model whose first succeed_after requests fail with a provider overload (HTTP 529)."""
    calls: list[int] = []
    inner = scripted(bad_times=0)

    def model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        calls.append(1)
        if len(calls) <= succeed_after:
            raise ModelHTTPError(status_code=529, model_name="scripted", body={"error": "overloaded"})
        return inner(messages, info)

    return FunctionModel(model), calls


def test_one_provider_failure_is_retried() -> None:
    model, _ = failing_then(succeed_after=1)
    r = client(model).post("/scout", json={"question": QUESTION})
    assert r.status_code == 200 and len(r.json()["answer"]["candidates"]) == 3


def test_a_second_provider_failure_gets_502_without_the_providers_message() -> None:
    model, calls = failing_then(succeed_after=99)
    r = client(model).post("/scout", json={"question": QUESTION})
    assert r.status_code == 502
    body = r.json()
    assert body["error"] == "provider_error" and "overloaded" not in json.dumps(body)
    assert len(calls) == PROVIDER_ATTEMPTS


# ---------------------------------------------------------------- CORS (Task 26)

SITE = "https://sitescout.example.app"


def cors_client(origins: list[str]) -> TestClient:
    return TestClient(create_app(store=Store(STORE_DIR), model=FunctionModel(no_model), origins=origins))


def test_cors_is_off_without_origins() -> None:
    response = client().get("/health", headers={"Origin": SITE})
    assert "access-control-allow-origin" not in response.headers


def test_the_site_may_call_the_api_and_read_retry_after() -> None:
    api = cors_client([SITE])

    preflight = api.options(
        "/scout",
        headers={
            "Origin": SITE,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-access-key",
        },
    )
    assert preflight.status_code == 200
    assert preflight.headers["access-control-allow-origin"] == SITE
    allowed = {h.strip().lower() for h in preflight.headers["access-control-allow-headers"].split(",")}
    assert {"content-type", "x-access-key"} <= allowed
    assert "access-control-allow-credentials" not in preflight.headers

    response = api.get("/health", headers={"Origin": SITE})
    assert response.headers["access-control-allow-origin"] == SITE
    assert response.headers["access-control-expose-headers"] == "Retry-After"


def test_another_origin_is_refused() -> None:
    api = cors_client([SITE])
    preflight = api.options(
        "/scout", headers={"Origin": "https://elsewhere.example", "Access-Control-Request-Method": "POST"}
    )
    assert preflight.status_code == 400
    response = api.get("/health", headers={"Origin": "https://elsewhere.example"})
    assert "access-control-allow-origin" not in response.headers


def test_cors_origins_are_read_strictly() -> None:
    assert cors_origins(None) == []
    assert cors_origins("") == []
    assert cors_origins(f" {SITE}/ , http://localhost:4173") == [SITE, "http://localhost:4173"]
    for bad in ["*", "sitescout.example.app", "https://sitescout.example.app/path", "https://*.up.railway.app"]:
        with pytest.raises(ValueError, match="isn't an origin"):
            cors_origins(bad)
