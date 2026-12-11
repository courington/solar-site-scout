"""The deployment's pieces that run offline: the Volume's file list, make examples and the Modal secret's contents.

Nothing here calls Modal or a model provider; the Modal app is only imported, and only when modal is installed.
"""

import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel

from scripts import make_examples, modal_secret
from sitescout.api import EXAMPLES_FILE, create_app
from sitescout.store import STORE_FILES, Store
from tests.fixtures.build_fixture_store import STORE_DIR
from tests.test_validator import scripted

pytestmark = pytest.mark.filterwarnings("ignore::pydantic_ai.usage.CostNotFoundWarning")


def store_files_only(tmp_path: Path) -> Path:
    """A store directory holding only what make upload-data sends to the Volume."""
    d = tmp_path / "volume"
    d.mkdir()
    for name in STORE_FILES:
        shutil.copy(STORE_DIR / name, d / name)
    return d


def test_the_uploaded_files_are_all_the_api_needs(tmp_path: Path) -> None:
    d = store_files_only(tmp_path)
    store = Store(d)
    assert len(store.embeddings().fragment_ids) > 0
    site = json.loads((d / "reference_sites.json").read_text())[0]["name"]
    assert store.reference_site(site)["name"] == site
    client = TestClient(create_app(store=store, model=FunctionModel(scripted(bad_times=0))))
    assert client.get("/cells.geojson").status_code == 200
    assert client.get("/health").json()["manifest"] == json.loads((d / "manifest.json").read_text())
    assert client.post("/scout", json={"question": "Flat land in eastern Colorado"}).status_code == 200


def test_make_examples_stores_what_scout_returned_and_the_api_serves_it_cached(tmp_path: Path) -> None:
    d = store_files_only(tmp_path)
    client = TestClient(create_app(store=Store(d), model=FunctionModel(scripted(bad_times=0))))
    questions = ("Flat land in eastern Colorado", "Flat land in Weld County please")
    examples = make_examples.build(client, questions)
    make_examples.write(d / EXAMPLES_FILE, examples)
    assert not (d / "examples.json.tmp").exists()

    def no_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise AssertionError("/examples must not call the model")

    served = TestClient(create_app(store=Store(d), model=FunctionModel(no_model))).get("/examples").json()
    assert [e["question"] for e in served] == list(questions)
    assert all(e["response"]["cached"] for e in served)
    assert served[0]["response"]["answer"] == examples[0].response.answer.model_dump(mode="json")


def test_make_examples_writes_nothing_when_a_question_fails(tmp_path: Path) -> None:
    d = store_files_only(tmp_path)
    client = TestClient(create_app(store=Store(d), model=FunctionModel(scripted(bad_times=0))))
    with pytest.raises(RuntimeError, match="422"):
        make_examples.build(client, ("Flat land in eastern Colorado", "too short"))
    assert not (d / EXAMPLES_FILE).exists()


def test_the_example_questions_are_eval_cases() -> None:
    cases = (Path(__file__).resolve().parents[2] / "evals" / "cases.yaml").read_text()
    for q in make_examples.QUESTIONS:
        assert " ".join(q.split()[:6]) in " ".join(cases.split()), q


def test_the_modal_secret_takes_only_its_names_with_values() -> None:
    dotenv = "\n".join(
        [
            "# comment",
            "ANTHROPIC_API_KEY=a",
            "OPENAI_API_KEY=o",
            "LOGFIRE_TOKEN=l",
            "SUPABASE_URL=https://x.supabase.co",
            "SUPABASE_SECRET_KEY=s",
            "SUPABASE_POOLER_URL=postgres://user:pw@host/db",
            "SUPABASE_PUBLISHABLE_KEY=p",
            "IP_HASH_SECRET=i",
            "DAILY_SPEND_CAP_USD=",
            "SITESCOUT_MODEL=anthropic:claude-haiku-5-5",
        ]
    )
    values = modal_secret.secret_values(dotenv + '\nexport LOGFIRE_TOKEN="quoted"')
    assert values == {
        "ANTHROPIC_API_KEY": "a",
        "LOGFIRE_TOKEN": "quoted",
        "SUPABASE_URL": "https://x.supabase.co",
        "SUPABASE_SECRET_KEY": "s",
        "IP_HASH_SECRET": "i",
    }
    with pytest.raises(SystemExit, match="IP_HASH_SECRET"):
        modal_secret.secret_values(dotenv.replace("IP_HASH_SECRET=i", "IP_HASH_SECRET="))


def test_the_modal_app_defines_the_web_endpoint() -> None:
    pytest.importorskip("modal")
    from deploy import modal_app

    assert modal_app.app.name == "sitescout"
    assert modal_app.MODEL == "anthropic:claude-haiku-5-5" and modal_app.THINKING == "off"
    assert isinstance(modal_app.web, modal_app.modal.Function)
