"""The README against SPEC.md's README and Demo section: the model and cost table is generated from evals/results/,
not typed by hand, and the Limitations match the spec word for word."""

import json
from pathlib import Path

import pytest
from evals.readme_table import END, README, SPEC, START, main, median_cost, prices_read, render, replace_table

PRICES_LINE = "- **Prices (read 2026-12-11 from [Anthropic's pricing page](https://example.com/pricing), USD per million tokens):**"
HAIKU = "anthropic:claude-haiku-5-5"


def write(directory: Path, name: str, thinking: str | None, passed: int, costs: list[float | None]) -> None:
    record = {
        "model": HAIKU,
        "date": "2026-12-11",
        "score": {"passed": passed, "total": 24},
        "summary": {"p50_latency_ms": 7662.5, "p95_latency_ms": 11076.3},
        "cases": [{"cost_usd": c} for c in costs],
    }
    if thinking is not None:
        record["thinking"] = thinking
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(record))


def test_prices_read_comes_from_the_spec():
    assert prices_read(PRICES_LINE) == ("2026-12-11", "Anthropic's pricing page", "https://example.com/pricing")
    with pytest.raises(ValueError):
        prices_read("no prices here")


def test_median_cost_skips_cases_without_a_cost():
    assert median_cost({"cases": [{"cost_usd": 0.001}, {"cost_usd": None}, {"cost_usd": 0.003}]}) == 0.002
    assert median_cost({"cases": [{"cost_usd": None}]}) is None


def test_one_row_per_level_from_its_latest_run(tmp_path: Path):
    write(tmp_path, "anthropic_claude-haiku-5-5-thinking-off-2026-12-10.json", "off", 21, [0.002])
    write(tmp_path, "anthropic_claude-haiku-5-5-thinking-off-2026-12-11.json", "off", 24, [0.001, 0.002, 0.009])
    write(tmp_path, "anthropic_claude-haiku-5-5-2026-12-10.json", None, 22, [0.004])  # before the field existed

    table = render(tmp_path, PRICES_LINE).splitlines()

    assert table[2].startswith("| Claude Haiku 5.5 | medium (not set) | 22 of 24 | $0.0040 |")
    assert table[3].startswith("| Claude Haiku 5.5 **(default)** | off | 24 of 24 | $0.0020 | 7.7 s | 11.1 s | 2 |")
    assert table[3].endswith("-thinking-off-2026-12-11.json) |")
    assert table[-1].startswith("Costs use prices read on 2026-12-11 from [Anthropic's pricing page]")


def test_replace_table_keeps_the_rest_of_the_readme():
    text = f"intro\n{START}\nold\n{END}\noutro\n"
    assert replace_table(text, "new") == f"intro\n{START}\nnew\n{END}\noutro\n"
    with pytest.raises(ValueError):
        replace_table("no markers", "new")


def test_the_committed_readme_is_up_to_date():
    assert main(["--check"]) == 0, "run `make readme-table` and commit README.md"


def section(text: str, heading: str) -> str:
    """The body of a `## heading` section, up to the next `## ` heading."""
    body = text.split(f"\n## {heading}\n", 1)[1]
    return body.split("\n## ", 1)[0]


def bullets(body: str) -> list[str]:
    return [line for line in body.splitlines() if line.startswith("- ")]


def test_readme_limitations_match_the_spec_word_for_word():
    spec = bullets(section(SPEC.read_text(), "Limitations"))
    assert spec, "SPEC.md's Limitations section has no bullets"
    assert bullets(section(README.read_text(), "Limitations")) == spec
