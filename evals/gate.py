"""Check a change's committed eval results (SPEC.md, Evals, CI). Offline: no provider key, no store.

    make gate [MODEL=<id>] [THINKING=<level>]      # against origin/main, as CI does
    python -m evals.gate --base <a copy of main's api/sitescout and evals>

Live evals run on the owner's machine (`make evals`), and the results file is committed with the change. When
the gated files (`run.GATED_FILES`) match main's, the gate passes with nothing to check. Otherwise it passes when,
among the results files the change adds for the model and thinking level:

- the newest was produced by the current code (its `code_hash` matches `run.GATED_FILES` now), and
- it scores at least 22 of 24, and no more than 2 cases below main's latest result for that model and level.

Prints a Markdown verdict, appends it to the GitHub job summary when there is one, and exits 1 on failure.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from evals.run import RESULTS_DIR, code_hash, file_stem

MIN_PASSED = 22  # SPEC.md, Evals: the pass bar (owner-set; ask before changing)
MAX_DROP = 2  # SPEC.md, Evals: at most 2 cases below main's latest result
# SPEC.md, Model and Cost: the proposed default (Decision 7, owner to confirm at Checkpoint 5)
DEFAULT_MODEL = "anthropic:claude-haiku-5-5"
DEFAULT_THINKING = "off"

_RUN = re.compile(r"-(\d{4}-\d{2}-\d{2})(?:-(\d+))?$")


def base_hash(base: Path) -> str | None:
    """The gated files' hash in main's copy, or None if any is missing there (so a fresh run is needed)."""
    try:
        return code_hash(base)
    except FileNotFoundError:
        return None


def run_order(path: Path) -> tuple[str, int] | None:
    """(date, same-day run number) from a results file name, or None if the name has no date."""
    m = _RUN.search(path.stem)
    return (m.group(1), int(m.group(2) or 1)) if m else None


def runs_for(paths: list[Path], model: str, thinking: str | None) -> list[Path]:
    """The results files for this model and thinking level, oldest first."""
    level = None if thinking in (None, "default") else thinking
    prefix = file_stem(model, "", level)  # "<model>[-thinking-<level>]-"
    runs = [(run_order(p), p) for p in paths if run_order(p) and _RUN.sub("", p.stem) + "-" == prefix]
    return [p for _, p in sorted(runs)]


def baseline_for(directory: Path, model: str, thinking: str | None) -> Path | None:
    """The latest results file in directory for this model and thinking level."""
    runs = runs_for(sorted(directory.glob("*.json")), model, thinking)
    return runs[-1] if runs else None


def verdict(
    record: dict[str, Any], baseline: dict[str, Any] | None, min_passed: int = MIN_PASSED, max_drop: int = MAX_DROP
) -> list[str]:
    """The reasons a run's score fails; empty when it passes."""
    passed, total = record["score"]["passed"], record["score"]["total"]
    reasons = []
    if passed < min_passed:
        reasons.append(f"{passed} of {total} passed; the bar is {min_passed}")
    if baseline is not None:
        drop = baseline["score"]["passed"] - passed
        if drop > max_drop:
            reasons.append(
                f"{drop} cases below main's {baseline['score']['passed']} of {baseline['score']['total']} "
                f"({baseline['date']}); at most {max_drop} allowed"
            )
    return reasons


def check(
    results_dir: Path,
    baseline_dir: Path,
    model: str,
    thinking: str,
    current_hash: str,
    base_hash: str | None = None,
) -> tuple[list[str], list[str]]:
    """(failure reasons, notes) for the results files results_dir adds over baseline_dir."""
    if base_hash == current_hash:
        return [], ["the gated files match main's: no fresh run needed"]
    on_main = {p.name for p in baseline_dir.glob("*.json")}
    added = runs_for([p for p in sorted(results_dir.glob("*.json")) if p.name not in on_main], model, thinking)
    run = f"make evals MODEL={model} THINKING={thinking}"
    if not added:
        return [f"no new results file for {model}, thinking {thinking}: run `{run}` and commit it"], []
    newest = added[-1]
    record = json.loads(newest.read_text())
    notes = [f"newest added results file: `{newest.name}`"]
    if record.get("code_hash") != current_hash:
        return [f"`{newest.name}` was produced by different code (the gated files changed since): run `{run}`"], notes
    base_path = baseline_for(baseline_dir, model, thinking)
    baseline = json.loads(base_path.read_text()) if base_path else None
    score = record["score"]
    notes.append(
        f"{score['passed']} of {score['total']} passed, against "
        + (
            f"main's {baseline['score']['passed']} of {baseline['score']['total']} (`{base_path.name}`)"
            if baseline
            else "no baseline on main for this model and level"
        )
    )
    return verdict(record, baseline), notes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", type=Path, required=True, help="a copy of main's api/sitescout and evals")
    parser.add_argument("--results-dir", type=Path, default=RESULTS_DIR, help="this change's evals/results")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking", default=DEFAULT_THINKING)
    args = parser.parse_args(argv)

    base_results = args.base / "evals" / "results"
    reasons, notes = check(args.results_dir, base_results, args.model, args.thinking, code_hash(), base_hash(args.base))
    lines = [f"### Eval gate: {'failed' if reasons else 'passed'}", ""]
    lines += [f"- {n}" for n in notes] + [f"- **{r}**" for r in reasons]
    text = "\n".join(lines) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)
    return 1 if reasons else 0


if __name__ == "__main__":
    sys.exit(main())
