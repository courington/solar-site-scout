"""Pass or fail a live eval run (SPEC.md, Evals, CI).

    python -m evals.gate --results <results file> --baseline-dir <main's evals/results>

A run fails below 22 of 24 cases, or more than 2 cases below main's latest committed result for the same model
and thinking level. With no baseline for that model and level, only the 22 bar applies. Prints a Markdown
verdict and appends it to the GitHub job summary when there is one; exits 1 on failure.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from evals.run import file_stem

MIN_PASSED = 22  # SPEC.md, Evals: the pass bar (owner-set; ask before changing)
MAX_DROP = 2  # SPEC.md, Evals: at most 2 cases below main's latest result

_RUN = re.compile(r"-(\d{4}-\d{2}-\d{2})(?:-(\d+))?$")


def run_order(path: Path) -> tuple[str, int] | None:
    """(date, same-day run number) from a results file name, or None if the name has no date."""
    m = _RUN.search(path.stem)
    return (m.group(1), int(m.group(2) or 1)) if m else None


def baseline_for(directory: Path, model: str, thinking: str | None) -> Path | None:
    """The latest results file in directory for this model and thinking level."""
    level = None if thinking in (None, "default") else thinking
    prefix = file_stem(model, "", level)  # "<model>[-thinking-<level>]-"
    runs = []
    for path in directory.glob("*.json"):
        order = run_order(path)
        if order and _RUN.sub("", path.stem) + "-" == prefix:
            runs.append((order, path))
    return max(runs)[1] if runs else None


def verdict(
    record: dict[str, Any], baseline: dict[str, Any] | None, min_passed: int = MIN_PASSED, max_drop: int = MAX_DROP
) -> list[str]:
    """The reasons the run fails; empty when it passes."""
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", type=Path, required=True, help="this run's results file")
    parser.add_argument("--baseline-dir", type=Path, help="main's evals/results directory")
    args = parser.parse_args(argv)

    record = json.loads(args.results.read_text())
    base_path = baseline_for(args.baseline_dir, record["model"], record.get("thinking")) if args.baseline_dir else None
    baseline = json.loads(base_path.read_text()) if base_path else None
    reasons = verdict(record, baseline)

    score = record["score"]
    against = (
        f"main's {baseline['score']['passed']} of {baseline['score']['total']} ({base_path.name})"
        if baseline
        else "no baseline on main for this model and thinking level"
    )
    lines = [f"### Gate: {'failed' if reasons else 'passed'}", ""]
    lines.append(f"{score['passed']} of {score['total']} passed, against {against}.")
    lines += [f"- {r}" for r in reasons]
    text = "\n".join(lines) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write("\n" + text)
    return 1 if reasons else 0


if __name__ == "__main__":
    sys.exit(main())
