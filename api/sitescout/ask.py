"""Ask the agent one question from the command line, traced to Logfire (until the API lands in Task 19).

Run from api/ after make extract:  uv run python -m sitescout.ask "Find flat land near Pueblo"
The model comes from SITESCOUT_MODEL (or --model) and spends money like any live question; the per-query hard
caps still apply. Prints the answer as JSON on stdout and the trace id on stderr.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from pydantic_ai.models import Model

from sitescout.agent import ScoutRun, run_scout
from sitescout.observability import configure
from sitescout.store import Store

DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def ask(question: str, data_dir: Path = DATA_DIR, model: Model | str | None = None, console: bool = False) -> ScoutRun:
    configure(console=console)
    return asyncio.run(run_scout(question, Store(data_dir), model=model))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("question")
    ap.add_argument("--model", help="a Pydantic AI model id; defaults to SITESCOUT_MODEL")
    ap.add_argument("--data-dir", type=Path, default=DATA_DIR, help="the store (default: the repo's data/)")
    ap.add_argument("--console", action="store_true", help="also print the spans locally")
    args = ap.parse_args()
    run = ask(args.question, args.data_dir, args.model, args.console)
    print(run.answer.model_dump_json(indent=2))
    print(f"trace_id {run.trace_id}", file=sys.stderr)


if __name__ == "__main__":
    main()
