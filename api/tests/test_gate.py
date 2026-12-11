"""The offline eval gate: a fresh results file from the current code, the 22 of 24 bar and the drop from main's
latest result (SPEC.md, Evals, CI)."""

import json
from pathlib import Path

import pytest
from evals.gate import base_hash, baseline_for, check, main, run_order, verdict
from evals.run import GATED_FILES, ROOT, code_hash

HAIKU = "anthropic:claude-haiku-5-5"
HASH = "c0de"


def record(passed: int, total: int = 24, thinking: str = "off", code: str | None = HASH) -> dict:
    return {
        "model": HAIKU,
        "thinking": thinking,
        "date": "2026-12-11",
        "code_hash": code,
        "score": {"passed": passed, "total": total},
    }


def write(directory: Path, name: str, rec: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(rec))
    return path


OFF = "anthropic_claude-haiku-5-5-thinking-off-"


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
    assert run_order(Path(f"{OFF}2026-12-10.json")) == ("2026-12-10", 1)
    assert run_order(Path(f"{OFF}2026-12-10-5.json")) == ("2026-12-10", 5)
    assert run_order(Path("notes.json")) is None


def test_baseline_is_the_latest_run_for_the_same_model_and_level(tmp_path: Path) -> None:
    write(tmp_path, f"{OFF}2026-12-10.json", record(21))
    write(tmp_path, f"{OFF}2026-12-10-10.json", record(22))
    write(tmp_path, f"{OFF}2026-12-10-9.json", record(20))
    write(tmp_path, "anthropic_claude-haiku-5-5-thinking-low-2026-12-11.json", record(9, thinking="low"))
    write(tmp_path, "anthropic_claude-haiku-5-5-2026-12-11.json", record(19, thinking="default"))

    assert baseline_for(tmp_path, HAIKU, "off").name == f"{OFF}2026-12-10-10.json"  # 10 after 9, not as text
    assert baseline_for(tmp_path, HAIKU, "low").name.endswith("thinking-low-2026-12-11.json")
    assert baseline_for(tmp_path, HAIKU, "default").name == "anthropic_claude-haiku-5-5-2026-12-11.json"
    assert baseline_for(tmp_path, HAIKU, "high") is None
    assert baseline_for(tmp_path, "openai:gpt-mini", "off") is None


@pytest.fixture
def dirs(tmp_path: Path) -> tuple[Path, Path]:
    """main's results (one 24 of 24 run) and the change's results (main's files plus what it adds)."""
    main_dir, change = tmp_path / "main", tmp_path / "change"
    for d in (main_dir, change):
        write(d, f"{OFF}2026-12-10.json", record(24, code="old"))
    return change, main_dir


def test_passes_with_a_fresh_file_from_the_current_code(dirs: tuple[Path, Path]) -> None:
    change, main_dir = dirs
    write(change, f"{OFF}2026-12-11.json", record(22))
    reasons, notes = check(change, main_dir, HAIKU, "off", HASH)
    assert reasons == []
    assert any("22 of 24 passed, against main's 24 of 24" in n for n in notes)


def test_unchanged_gated_files_need_no_fresh_run(dirs: tuple[Path, Path]) -> None:
    change, main_dir = dirs
    reasons, notes = check(change, main_dir, HAIKU, "off", HASH, base_hash=HASH)
    assert reasons == [] and "no fresh run needed" in notes[0]


def test_base_hash_is_none_when_main_lacks_a_gated_file(tmp_path: Path) -> None:
    assert base_hash(tmp_path) is None


def test_fails_with_no_new_results_file(dirs: tuple[Path, Path]) -> None:
    change, main_dir = dirs
    write(change, "anthropic_claude-haiku-5-5-thinking-low-2026-12-11.json", record(24, thinking="low"))
    (reason,) = check(change, main_dir, HAIKU, "off", HASH)[0]
    assert "no new results file" in reason and "make evals" in reason


def test_fails_when_the_newest_file_came_from_other_code(dirs: tuple[Path, Path]) -> None:
    change, main_dir = dirs
    write(change, f"{OFF}2026-12-11.json", record(24))  # fresh, but then the prompt changed again
    write(change, f"{OFF}2026-12-11-2.json", record(24, code="stale"))
    (reason,) = check(change, main_dir, HAIKU, "off", HASH)[0]
    assert "different code" in reason


def test_a_file_from_before_code_hashes_is_never_fresh(dirs: tuple[Path, Path]) -> None:
    change, main_dir = dirs
    write(change, f"{OFF}2026-12-11.json", record(24, code=None))
    assert "different code" in check(change, main_dir, HAIKU, "off", HASH)[0][0]


def test_fails_below_the_bar_and_too_far_below_main(dirs: tuple[Path, Path]) -> None:
    change, main_dir = dirs
    write(change, f"{OFF}2026-12-11.json", record(21))
    reasons, _ = check(change, main_dir, HAIKU, "off", HASH)
    assert len(reasons) == 2


def test_code_hash_covers_every_gated_file(tmp_path: Path) -> None:
    for name in GATED_FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(name)
    before = code_hash(tmp_path)
    for name in GATED_FILES:
        (tmp_path / name).write_text(name + " edited")
        assert code_hash(tmp_path) != before, name
        (tmp_path / name).write_text(name)
    assert code_hash(tmp_path) == before
    assert all((ROOT / name).exists() for name in GATED_FILES)


def test_main_exits_1_and_writes_the_job_summary(dirs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    change, main_dir = dirs
    base = main_dir.parent / "base"  # main's tree: --base reads base/evals/results
    (base / "evals").mkdir(parents=True)
    main_dir.rename(base / "evals" / "results")
    summary = change.parent / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    monkeypatch.setattr("evals.gate.code_hash", lambda root=None: HASH if root is None else "main")
    args = ["--base", str(base), "--results-dir", str(change), "--model", HAIKU, "--thinking", "off"]

    assert main(args) == 1  # nothing added yet
    write(change, f"{OFF}2026-12-11.json", record(23))
    assert main(args) == 0
    text = summary.read_text()
    assert "Eval gate: failed" in text and "Eval gate: passed" in text
