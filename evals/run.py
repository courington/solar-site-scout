"""Run the eval suite and write a results file (SPEC.md, Evals).

    make evals MODEL=<pydantic-ai model id> [THINKING=off|minimal|low|medium|high]   # live: spends money, ask first

Cases run one at a time against the local store, stopping once the run's spend reaches the cap. Each case
passes when every check passes. The results file (evals/results/<model>-<date>.json) holds the score, cost,
latency, tool calls and recall@10, and no per-cell values: those stay out of git until SPEC.md Open Question 3
(share-alike licensing) is settled. The reasons for each failed check, which name cells, go to
evals/results/details/, which git ignores.
"""

import argparse
import asyncio
import hashlib
import json
import os
import re
import statistics
from datetime import date as Date
from pathlib import Path
from typing import Any

import logfire
from pydantic_ai.models import Model
from pydantic_evals import Case, Dataset
from pydantic_evals.reporting import EvaluationReport

from evals.evaluators import CASES_PATH, CaseSpec, EvalRun, ScoutChecks, eval_run_from, load_cases
from sitescout.agent import THINKING_LEVELS, BudgetExceeded, model_id, run_scout
from sitescout.store import Store

ROOT = Path(__file__).resolve().parents[1]
RESULTS_DIR = ROOT / "evals" / "results"
DATA_DIR = ROOT / "data"
# SPEC.md, Evals (CI): the files a results file vouches for. A change to any of them needs a fresh run before the
# PR merges; the CI gate compares this hash with the one in the PR's newest results file.
GATED_FILES = (
    "api/sitescout/agent.py",
    "api/sitescout/tools.py",
    "api/sitescout/models.py",
    "api/sitescout/thresholds.py",
    "api/sitescout/validator.py",
    "evals/cases.yaml",
    "evals/evaluators.py",
    "evals/run.py",
)
# SPEC.md, Evals (CI): a run spends at most $1
DEFAULT_SPEND_CAP_USD = 1.0


def build_dataset(cases: list[CaseSpec], store: Store) -> Dataset[str, EvalRun, CaseSpec]:
    return Dataset(
        name="sitescout",
        cases=[Case(name=c.id, inputs=c.question, metadata=c) for c in cases],
        evaluators=[ScoutChecks(store=store)],
    )


async def run_cases(
    dataset: Dataset[str, EvalRun, CaseSpec],
    store: Store,
    model: Model | str | None = None,
    spend_cap_usd: float | None = DEFAULT_SPEND_CAP_USD,
    spent_usd: float = 0.0,
    thinking: str | None = None,
) -> tuple[EvaluationReport, dict[str, dict[str, Any]]]:
    """Run every case once, in order; returns the report and, per case, the reasons for each failed check."""
    spent = [spent_usd]

    async def task(question: str) -> EvalRun:
        if spend_cap_usd is not None and spent[0] >= spend_cap_usd:
            return EvalRun(answer=None, steps=[], usage=None, error=f"spend cap ${spend_cap_usd:.2f} reached")
        try:
            run = eval_run_from(await run_scout(question, store, model=model, thinking=thinking))
        except BudgetExceeded as e:
            run = EvalRun(answer=None, steps=e.steps, usage=e.usage, budget_reason=e.reason)
        except Exception as e:  # a provider error fails the case, not the suite
            run = EvalRun(answer=None, steps=[], usage=None, error=f"{type(e).__name__}: {e}")
        if run.usage is not None and run.usage.cost_usd is not None:
            spent[0] += run.usage.cost_usd
        return run

    report = await dataset.evaluate(task, max_concurrency=1, progress=False)
    details = {
        c.name: {
            "question": c.inputs,
            "failed": {name: r.reason for name, r in c.assertions.items() if not r.value},
        }
        for c in report.cases
    }
    return report, details


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    return statistics.quantiles(values, n=100, method="inclusive")[q - 1]


def mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 4) if values else None


def results_record(
    report: EvaluationReport,
    details: dict[str, dict[str, Any]],
    model: str,
    date: str,
    manifest: dict[str, Any],
    thinking: str | None = None,
    code: str | None = None,
) -> dict[str, Any]:
    """The results file's content: scores and aggregates only, no cell ids or per-cell values."""
    cases = []
    for c in report.cases:
        run: EvalRun = c.output
        spec: CaseSpec = c.metadata
        failed = sorted(name for name, r in c.assertions.items() if not r.value)
        u = run.usage
        cases.append(
            {
                "id": spec.id,
                "category": spec.category,
                "passed": not failed,
                "failed_checks": failed,
                "candidates": len(run.answer.candidates) if run.answer else None,
                "tool_calls": run.tool_calls,
                "validator_retries": run.validator_retries,
                "requests": u.requests if u else None,
                "tokens": u.input_tokens + u.output_tokens if u else None,
                "cost_usd": u.cost_usd if u else None,
                "latency_ms": u.latency_ms if u else None,
                "recall_at_10": c.metrics.get("recall_at_10"),
                "budget_reason": run.budget_reason,
                "error": run.error,
            }
        )
    ran = [c for c in cases if c["latency_ms"] is not None]
    costs = [c["cost_usd"] for c in ran if c["cost_usd"] is not None]
    latencies = [float(c["latency_ms"]) for c in ran]
    recalls = [c["recall_at_10"] for c in cases if c["recall_at_10"] is not None]
    return {
        "model": model,
        "thinking": thinking or "default",
        "date": date,
        "code_hash": code,
        "sources": manifest.get("sources", {}),
        "score": {"passed": sum(c["passed"] for c in cases), "total": len(cases)},
        "summary": {
            "mean_cost_usd": round(statistics.fmean(costs), 6) if costs else None,
            "total_cost_usd": round(sum(costs), 6) if costs else None,
            "p50_latency_ms": percentile(latencies, 50),
            "p95_latency_ms": percentile(latencies, 95),
            "mean_tool_calls": mean([float(c["tool_calls"]) for c in ran]),
            "mean_recall_at_10": mean(recalls),
        },
        "cases": cases,
    }


def code_hash(root: Path = ROOT) -> str:
    """SHA-256 over the gated files' paths and contents: which code a results file was produced by."""
    h = hashlib.sha256()
    for name in GATED_FILES:
        h.update(name.encode() + b"\0" + (root / name).read_bytes() + b"\0")
    return h.hexdigest()


def file_stem(model: str, date: str, thinking: str | None = None) -> str:
    level = f"-thinking-{thinking}" if thinking else ""
    return f"{re.sub(r'[^A-Za-z0-9._-]+', '_', model)}{level}-{date}"


def free_stem(directory: Path, stem: str) -> str:
    """The stem, or stem-2, stem-3...: a second run on the same day never overwrites the first's results."""
    n, candidate = 1, stem
    while (directory / f"{candidate}.json").exists():
        n += 1
        candidate = f"{stem}-{n}"
    return candidate


def markdown_summary(record: dict[str, Any]) -> str:
    score = record["score"]
    s = {k: "n/a" if v is None else v for k, v in record["summary"].items()}
    lines = [
        f"## sitescout evals: {record['model']}, thinking {record.get('thinking', 'default')} ({record['date']})",
        "",
        f"**{score['passed']} of {score['total']} cases passed.** Mean cost (USD) {s['mean_cost_usd']}, "
        f"p50 {s['p50_latency_ms']} ms, p95 {s['p95_latency_ms']} ms, mean tool calls {s['mean_tool_calls']}, "
        f"mean recall@10 {s['mean_recall_at_10']}.",
        "",
        "| Case | Category | Passed | Failed checks |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {c['id']} | {c['category']} | {'yes' if c['passed'] else 'no'} | {', '.join(c['failed_checks'])} |"
        for c in record["cases"]
    ]
    return "\n".join(lines) + "\n"


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", required=True, help="a Pydantic AI model id, such as anthropic:<model>")
    parser.add_argument("--cases", type=Path, default=CASES_PATH)
    parser.add_argument("--data", type=Path, default=DATA_DIR)
    parser.add_argument("--spend-cap", type=float, default=DEFAULT_SPEND_CAP_USD, help="USD for the whole run")
    parser.add_argument("--only", nargs="*", help="run only these case ids")
    parser.add_argument("--thinking", choices=THINKING_LEVELS, help="thinking level; default: the model's own")
    args = parser.parse_args()

    from sitescout.observability import configure

    configure()
    store = Store(args.data)
    manifest = json.loads((args.data / "manifest.json").read_text())
    cases = [c for c in load_cases(args.cases) if not args.only or c.id in args.only]
    today = Date.today().isoformat()
    code = code_hash()  # before the run: an edit made while it runs isn't what it measured
    thinking = args.thinking or os.environ.get("SITESCOUT_THINKING") or None
    with logfire.span(
        "sitescout evals", _tags=["eval"], model=args.model, thinking=thinking or "default", cases=len(cases)
    ):
        report, details = await run_cases(
            build_dataset(cases, store), store, args.model, args.spend_cap, thinking=thinking
        )
    record = results_record(report, details, model_id(args.model), today, manifest, thinking=thinking, code=code)

    stem = free_stem(RESULTS_DIR, file_stem(record["model"], today, thinking))
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    (RESULTS_DIR / f"{stem}.json").write_text(json.dumps(record, indent=2) + "\n")
    (RESULTS_DIR / "details").mkdir(exist_ok=True)
    (RESULTS_DIR / "details" / f"{stem}.json").write_text(json.dumps(details, indent=2) + "\n")
    summary = markdown_summary(record)
    print(summary)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(summary)


if __name__ == "__main__":
    asyncio.run(main())
