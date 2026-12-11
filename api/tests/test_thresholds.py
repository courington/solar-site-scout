"""Every threshold cites where it came from (SPEC.md: "Changing one is a spec change")."""

import ast
from pathlib import Path

from sitescout import thresholds

SOURCE = Path(thresholds.__file__).read_text()


def constant_lines() -> dict[str, int]:
    """Module-level UPPER_CASE assignments and their line numbers."""
    found = {}
    for node in ast.parse(SOURCE).body:
        targets = (
            node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []
        )
        for t in targets:
            if isinstance(t, ast.Name) and t.id.isupper():
                found[t.id] = node.lineno
    return found


def comment_above(lineno: int) -> str:
    """The contiguous block of comment lines directly above a line (1-based)."""
    lines = SOURCE.splitlines()
    block = []
    i = lineno - 2
    while i >= 0 and lines[i].lstrip().startswith("#"):
        block.append(lines[i])
        i -= 1
    return "\n".join(reversed(block))


def test_every_threshold_has_a_source_comment() -> None:
    missing = [name for name, line in constant_lines().items() if "Source:" not in comment_above(line)]
    assert not missing, f"thresholds without a 'Source:' comment directly above: {missing}"


def test_lit_threshold_is_calibrated_with_its_evidence() -> None:
    assert thresholds.LIT_MIN_RADIANCE == 0.6
    comment = comment_above(constant_lines()["LIT_MIN_RADIANCE"])
    assert "calibrated in Task 8" in comment and "UNCALIBRATED" not in comment


def test_dense_vegetation_threshold_is_calibrated_with_its_evidence() -> None:
    assert thresholds.DENSE_VEG_NDVI == 0.4
    comment = comment_above(constant_lines()["DENSE_VEG_NDVI"])
    assert "calibrated in Task 10" in comment and "NLCD" in comment


def test_snow_risk_covers_winter_and_mountain_spring() -> None:
    assert set(thresholds.WINTER_MONTHS) <= set(thresholds.SNOW_SEASON_MONTHS)
    assert thresholds.SNOW_RISK_MIN_ELEVATION_M == 2700.0


def test_spec_defaults() -> None:
    assert thresholds.FLAT_MAX_DEG == 5.0
    assert thresholds.FLAT_MIN_FRACTION == 0.6
    assert thresholds.UNFORESTED_MAX_DENSE_FRACTION == 0.2
    assert thresholds.MIN_CLEAR_FRACTION == 0.5


def test_per_query_caps_match_spec() -> None:
    assert thresholds.MAX_MODEL_REQUESTS == 10
    assert thresholds.MAX_TOTAL_TOKENS == 80_000
    assert thresholds.MAX_COST_USD == 0.03
    assert thresholds.MAX_WALL_SECONDS == 25
    assert thresholds.MAX_CANDIDATES == 10


def test_colorado_bounds() -> None:
    assert (thresholds.CO_MIN_LAT, thresholds.CO_MAX_LAT) == (37.0, 41.0)
    assert (thresholds.CO_MIN_LON, thresholds.CO_MAX_LON) == (-109.05, -102.05)


def test_state_line_tolerance_reaches_the_border_cells() -> None:
    # The six cells labeled with Wyoming counties have centers up to 0.0046 deg north of 41 N (Task 5).
    assert 0.0046 < thresholds.STATE_LINE_TOLERANCE_DEG <= 0.01
