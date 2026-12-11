"""The live eval gate: the 22 of 24 bar and the drop from main's latest result (SPEC.md, Evals, CI)."""

import json
from pathlib import Path

import pytest
from evals.gate import baseline_for, main, run_order, verdict

HAIKU = "anthropic:claude-haiku-5-5"


def record(passed: int, total: int = 24, date: str = "2026-12-10", thinking: str = "off") -> dict:
    return {"model": HAIKU, "thinking": thinking, "date": date, "score": {"passed": passed, "total": total}}


def write(directory: Path, name: str, rec: dict) -> Path:
    path = directory / name
    path.write_text(json.dumps(rec))
    return path


@pytest.mark.parametrize(
    ("passed", "base", "failures"),
    [
        (22, None, 0),  # at the bar, no baseline
        (24, None, 0),
        (21, None, 1),  # below the bar
        (22, 24, 0),  # exactly 2 below main
        (22, 25, 1),  # 3 below main (a hypothetical larger suite)
        (19, 24, 2),  # below the bar and too far below main
        (23, 21, 0),  # better than main
    ],
)
def test_verdict(passed: int, base: int | None, failures: int) -> None:
    baseline = record(base, total=max(base, 24)) if base is not None else None
    assert len(verdict(record(passed), baseline)) == failures


def test_run_order_reads_the_date_and_same_day_number() -> None:
    assert run_order(Path("anthropic_claude-haiku-5-5-thinking-off-2026-12-10.json")) == ("2026-12-10", 1)
    assert run_order(Path("anthropic_claude-haiku-5-5-thinking-off-2026-12-10-5.json")) == ("2026-12-10", 5)
    assert run_order(Path("notes.json")) is None


def test_baseline_is_the_latest_run_for_the_same_model_and_level(tmp_path: Path) -> None:
    write(tmp_path, "anthropic_claude-haiku-5-5-thinking-off-2026-12-10.json", record(21))
    write(tmp_path, "anthropic_claude-haiku-5-5-thinking-off-2026-12-10-10.json", record(22))
    write(tmp_path, "anthropic_claude-haiku-5-5-thinking-off-2026-12-10-9.json", record(20))
    write(tmp_path, "anthropic_claude-haiku-5-5-thinking-low-2026-12-11.json", record(9, thinking="low"))
    write(tmp_path, "anthropic_claude-haiku-5-5-2026-12-11.json", record(19, thinking="default"))

    assert baseline_for(tmp_path, HAIKU, "off").name.endswith("2026-12-10-10.json")  # 10 after 9, not as text
    assert baseline_for(tmp_path, HAIKU, "low").name.endswith("thinking-low-2026-12-11.json")
    assert baseline_for(tmp_path, HAIKU, "default").name == "anthropic_claude-haiku-5-5-2026-12-11.json"
    assert baseline_for(tmp_path, HAIKU, "high") is None
    assert baseline_for(tmp_path, "openai:gpt-mini", "off") is None


def test_main_exits_1_and_writes_the_job_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    base = tmp_path / "main"
    base.mkdir()
    write(base, "anthropic_claude-haiku-5-5-thinking-off-2026-12-10.json", record(24))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    ok = write(tmp_path, "ok.json", record(22, date="2026-12-11"))
    assert main(["--results", str(ok), "--baseline-dir", str(base)]) == 0
    bad = write(tmp_path, "bad.json", record(21, date="2026-12-11"))
    assert main(["--results", str(bad), "--baseline-dir", str(base)]) == 1
    assert main(["--results", str(ok)]) == 0  # no baseline directory: only the bar applies

    text = summary.read_text()
    assert "Gate: passed" in text and "Gate: failed" in text and "3 cases below main's 24 of 24" in text
