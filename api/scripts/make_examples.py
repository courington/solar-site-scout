"""Regenerate the cached example answers: `make examples` (spends money: one live run per question).

Each question goes through the API itself (create_app, without spend control) over the local store, with the
model from SITESCOUT_MODEL and SITESCOUT_THINKING, so a stored answer is exactly what POST /scout returned. All
must answer 200, or nothing is written. The result is examples.json in the store directory: git-ignored, because
it holds cell ids and values (Open Question 3), and uploaded to the Modal Volume by `make upload-data`.

Run it after a model, prompt or data change (SPEC.md, Deployment and Spend Control).
"""

import json
import os
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from sitescout.api import DATA_DIR, EXAMPLES_FILE, Example, ScoutResponse, create_app

# Each is an eval case that passes on the default model (evals/cases.yaml), so its stored answer has been checked.
# Together they show the main flow, a single county, similarity to a real plant, and an honest "not possible".
QUESTIONS = (
    # combined-flagship
    "Find flat, unforested land within 10 km of existing development in eastern Colorado that could suit "
    "utility-scale solar",
    # development-weld-5km
    "Cells within 5 km of a lit area in Weld County",
    # similarity-cogentrix-slv
    "Find land in the San Luis Valley that looks like the area around Cogentrix of Alamosa",
    # not-possible-interconnection
    "Which cells have 50 MW of interconnection capacity?",
)


def build(client: TestClient, questions: tuple[str, ...] = QUESTIONS) -> list[Example]:
    """Ask each question through the API; raise if any doesn't answer 200."""
    examples = []
    for question in questions:
        r = client.post("/scout", json={"question": question})
        if r.status_code != 200:
            raise RuntimeError(f"{question!r} answered {r.status_code}: {r.json().get('error', r.text[:200])}")
        response = ScoutResponse.model_validate(r.json())
        u = response.usage
        cost = f"${u.cost_usd:.4f}" if u.cost_usd is not None else "no price"
        print(f"{len(response.answer.candidates):>2} candidates · {cost} · {u.latency_ms / 1000:.1f} s · {question}")
        examples.append(Example(question=question, response=response))
    return examples


def write(path: Path, examples: list[Example]) -> None:
    """Write examples.json whole, so a half-finished run never replaces a good file."""
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps([e.model_dump(mode="json") for e in examples], indent=1))
    tmp.replace(path)


def main() -> None:
    from sitescout.observability import configure

    if not os.environ.get("SITESCOUT_MODEL"):
        sys.exit("Set SITESCOUT_MODEL (and SITESCOUT_THINKING) to the deployed model before regenerating examples.")
    configure()
    data_dir = Path(os.environ.get("SITESCOUT_DATA_DIR") or DATA_DIR)
    examples = build(TestClient(create_app(data_dir=data_dir)))
    write(data_dir / EXAMPLES_FILE, examples)
    total = sum(e.response.usage.cost_usd or 0 for e in examples)
    print(f"wrote {len(examples)} examples to {data_dir / EXAMPLES_FILE} (${total:.4f}); run make upload-data next")


if __name__ == "__main__":
    main()
