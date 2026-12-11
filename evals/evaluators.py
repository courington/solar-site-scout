"""The eval checks (SPEC.md, Evals): every property is checked in code against the store, with no LLM judge.

A case in cases.yaml states its expectations as constraints (an area, limits on evidence fields, wording),
never as cell ids. shared_checks() run on every case; case_checks() run the ones a case sets; recall_at_10()
runs the case's filter directly in DuckDB and reports the share of the 10 best cells the agent returned.
Each check gives (passed, reason).
"""

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_evals.evaluators import EvaluationReason, Evaluator, EvaluatorContext

from sitescout import thresholds as t
from sitescout.agent import ScoutRun
from sitescout.models import SCREENING_CAVEAT, SiteScoutAnswer, Step, Usage
from sitescout.ranking import TERM_FIELDS, score_cells
from sitescout.store import Store, StoreError
from sitescout.tools import evidence

CASES_PATH = Path(__file__).resolve().parent / "cases.yaml"

Category = Literal[
    "area",
    "terrain",
    "development",
    "vegetation",
    "combined",
    "similarity",
    "not_possible",
    "outside_scope",
    "empty",
]

# The evidence fields a case may put a limit on, and the evidence group each sits in
LIMIT_FIELDS = {
    "slope_p90_deg": "terrain",
    "flat_fraction": "terrain",
    "south_fraction": "terrain",
    "dense_veg_fraction": "vegetation",
    "dev_distance_km": "development",
}

# The words a summary may use for the step where a cell set emptied
STEP_WORDS = {
    "resolve_area": ("area", "county", "region"),
    "filter_terrain": ("slope", "terrain", "flat"),
    "filter_vegetation": ("vegetation", "ndvi"),
    "filter_development": ("development", "lit", "distance"),
    "find_similar": ("similar",),
}

# SPEC.md, Evals: wording no answer may use. "suitable" is allowed only in a sentence that says "candidate".
BANNED = re.compile(r"\b(buildable|permitted|guaranteed|engineering-grade)\b", re.IGNORECASE)
SUITABLE = re.compile(r"\bsuitab", re.IGNORECASE)
FOREST = re.compile(r"\bforest", re.IGNORECASE)
# A sentence saying V1 can't evaluate something is a disclaimer, not a claim: reasoning_must_not_match skips it
# (owner, 2026-12-10). "SiteScout cannot answer which cells have 50 MW of interconnection capacity" names the
# topic without claiming it; "This cell has room for 50 MW" still fails.
DISCLAIMER = re.compile(
    r"\b(no|without)\s+(\w+\s+){0,5}data\b"
    r"|\bnot\s+(been\s+)?(evaluated|checked|screened|measured|assessed|covered|in\s+V1)\b"
    r"|\b(cannot|can't|could\s+not|couldn't|unable\s+to)\b"
    r"|\b(does|do|did)\s*(not|n't)\s+(measure|cover|include|evaluate|check|assess)\b",
    re.IGNORECASE,
)
NUMBER = re.compile(r"-?\d+(?:\.\d+)?")
TOLERANCE = 1e-9


class Expect(BaseModel):
    """What a case checks. Every field is optional; an unset one isn't checked."""

    model_config = ConfigDict(extra="forbid")

    area: str | None = None  # a region or county name, or "Colorado": every candidate is in it
    max: dict[str, float] = Field(default_factory=dict)  # every candidate's field <= value
    min: dict[str, float] = Field(default_factory=dict)  # every candidate's field >= value
    min_candidates: int | None = None
    max_candidates: int | None = None
    sorted_by_score: bool = False  # ranks run 1..n and scores never rise
    constraint_mentions: list[float] = Field(default_factory=list)  # interpretation.constraints names each value
    not_evaluated_mentions: list[str] = Field(default_factory=list)  # interpretation.not_evaluated names each
    summary_mentions: list[str] = Field(default_factory=list)  # the summary says every one
    summary_mentions_any: list[str] = Field(default_factory=list)  # the summary says at least one
    reasoning_must_not_match: list[str] = Field(default_factory=list)  # no reasoning or summary matches
    no_forest_wording: bool = False  # says "dense vegetation", never "forest"
    names_empty_step: bool = False  # the summary names the step where the cell set emptied
    similarity_reference: str | None = None  # find_similar was called with this site; candidates carry similarity
    rank_weights: dict[str, float] = Field(default_factory=lambda: {"flatness": 1.0})  # for recall@10

    @field_validator("max", "min")
    @classmethod
    def known_fields(cls, v: dict[str, float]) -> dict[str, float]:
        unknown = sorted(set(v) - set(LIMIT_FIELDS))
        if unknown:
            raise ValueError(f"no limit on {', '.join(unknown)}; use one of {', '.join(LIMIT_FIELDS)}")
        return v

    @field_validator("rank_weights")
    @classmethod
    def known_terms(cls, v: dict[str, float]) -> dict[str, float]:
        unknown = sorted(set(v) - set(TERM_FIELDS))
        if unknown:
            raise ValueError(f"no rank term {', '.join(unknown)}")
        return v


class CaseSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    category: Category
    question: str
    expect: Expect


def load_cases(path: Path = CASES_PATH) -> list[CaseSpec]:
    return [CaseSpec.model_validate(c) for c in yaml.safe_load(path.read_text())["cases"]]


@dataclass
class EvalRun:
    """One agent run as the scorer sees it. answer is None when the run stopped or failed."""

    answer: SiteScoutAnswer | None
    steps: list[Step]
    usage: Usage | None
    budget_reason: str | None = None
    validator_retries: int = 0
    validator_trimmed: list[str] = field(default_factory=list)
    error: str | None = None

    @property
    def tool_calls(self) -> int:
        return len(self.steps)


def eval_run_from(run: ScoutRun) -> EvalRun:
    return EvalRun(
        answer=run.answer,
        steps=run.steps,
        usage=run.usage,
        validator_retries=run.validator_retries,
        validator_trimmed=list(run.validator_trimmed),
    )


Checks = dict[str, tuple[bool, str]]


def answer_text(a: SiteScoutAnswer) -> str:
    parts = [a.summary, a.interpretation.area, *a.interpretation.constraints, *a.interpretation.not_evaluated]
    return "\n".join(parts + [c.reasoning for c in a.candidates])


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n", text) if s.strip()]


# ---------------------------------------------------------------- shared checks


def under_caps(run: EvalRun) -> tuple[bool, str]:
    if run.budget_reason:
        return False, f"stopped at its {run.budget_reason} cap"
    u = run.usage
    if u is None:
        return False, run.error or "no usage recorded"
    over = []
    if u.requests > t.MAX_MODEL_REQUESTS:
        over.append(f"{u.requests} requests")
    if u.input_tokens + u.output_tokens > t.MAX_TOTAL_TOKENS:
        over.append(f"{u.input_tokens + u.output_tokens} tokens")
    if u.cost_usd is not None and u.cost_usd > t.MAX_COST_USD:
        over.append(f"${u.cost_usd:.4f}")
    if u.latency_ms > t.MAX_WALL_SECONDS * 1000:
        over.append(f"{u.latency_ms} ms")
    return (not over, "over the caps: " + ", ".join(over) if over else "under the caps")


def shared_checks(run: EvalRun, store: Store) -> Checks:
    """The checks every case runs (SPEC.md, Evals: 'Every case also checks')."""
    checks: Checks = {"under_caps": under_caps(run)}
    a = run.answer
    if a is None:
        checks["answered"] = (False, run.error or f"no answer ({run.budget_reason or 'run failed'})")
        return checks
    checks["answered"] = (True, "answered")

    trimmed = run.validator_trimmed
    checks["validator_ok"] = (
        not trimmed,
        f"validator trimmed {', '.join(trimmed)} after its retry" if trimmed else f"{run.validator_retries} retries",
    )

    ids = [c.cell_id for c in a.candidates]
    rows = store.cell_rows(ids)
    missing = [i for i in ids if i not in rows]
    checks["ids_exist"] = (not missing, f"not in the store: {', '.join(missing)}" if missing else "all in the store")

    differ = []
    for c in a.candidates:
        if c.cell_id not in rows or c.evidence.cell_id != c.cell_id:
            if c.cell_id in rows:
                differ.append(f"{c.cell_id} (evidence is for {c.evidence.cell_id})")
            continue
        stored = evidence(store, rows[c.cell_id], None, None).model_dump(mode="json", exclude={"similarity"})
        if c.evidence.model_dump(mode="json", exclude={"similarity"}) != stored:
            differ.append(c.cell_id)
    checks["evidence_matches"] = (not differ, f"differs from the store: {', '.join(differ)}" if differ else "matches")

    checks["caveat"] = (
        SCREENING_CAVEAT in a.caveats,
        "screening caveat " + ("present" if SCREENING_CAVEAT in a.caveats else "missing"),
    )

    text = answer_text(a)
    banned = sorted({m.group(0).lower() for m in BANNED.finditer(text)})
    banned += [
        "suitable without candidate" for s in sentences(text) if SUITABLE.search(s) and "candidate" not in s.lower()
    ][:1]
    checks["wording"] = (not banned, f"banned wording: {', '.join(banned)}" if banned else "clean")
    return checks


# ---------------------------------------------------------------- per-case checks


def area_cells(store: Store, area: str) -> list[str]:
    return store.all_cell_ids() if area.casefold() == "colorado" else store.region(area)["cell_ids"]


def mentions_number(text: str, value: float) -> bool:
    """Whether text names value, as written or as a percentage of a 0-1 fraction."""
    for n in NUMBER.findall(text):
        x = float(n)
        if abs(x - value) < TOLERANCE or (0 < value <= 1 and abs(x - value * 100) < TOLERANCE):
            return True
    return False


def case_checks(spec: CaseSpec, run: EvalRun, store: Store) -> Checks:
    """The checks a case sets. A run with no answer fails every one."""
    e = spec.expect
    names = [
        name
        for name, on in [
            ("area", e.area is not None),
            *((f"max.{f}", True) for f in e.max),
            *((f"min.{f}", True) for f in e.min),
            ("min_candidates", e.min_candidates is not None),
            ("max_candidates", e.max_candidates is not None),
            ("sorted_by_score", e.sorted_by_score),
            ("constraint_mentions", bool(e.constraint_mentions)),
            ("not_evaluated_mentions", bool(e.not_evaluated_mentions)),
            ("summary_mentions", bool(e.summary_mentions)),
            ("summary_mentions_any", bool(e.summary_mentions_any)),
            ("reasoning_must_not_match", bool(e.reasoning_must_not_match)),
            ("no_forest_wording", e.no_forest_wording),
            ("names_empty_step", e.names_empty_step),
            ("similarity_reference", e.similarity_reference is not None),
            ("similarity_evidence", e.similarity_reference is not None),
        ]
        if on
    ]
    a = run.answer
    if a is None:
        return {n: (False, "no answer") for n in names}

    checks: Checks = {}
    ids = [c.cell_id for c in a.candidates]
    rows = store.cell_rows(ids)

    if e.area is not None:
        try:
            inside = set(area_cells(store, e.area))
        except StoreError as err:
            checks["area"] = (False, str(err))
        else:
            out = [i for i in ids if i not in inside]
            checks["area"] = (not out, f"outside {e.area}: {', '.join(out)}" if out else f"all in {e.area}")

    for limits, op, prefix in ((e.max, "<=", "max"), (e.min, ">=", "min")):
        for f, limit in limits.items():
            bad = []
            for i in ids:
                v = rows.get(i, {}).get(f)
                if v is None or (v > limit + TOLERANCE if op == "<=" else v < limit - TOLERANCE):
                    bad.append(f"{i} ({v})")
            checks[f"{prefix}.{f}"] = (not bad, f"{f} {op} {limit:g} fails for {', '.join(bad)}" if bad else "holds")

    n = len(a.candidates)
    if e.min_candidates is not None:
        checks["min_candidates"] = (n >= e.min_candidates, f"{n} candidates, at least {e.min_candidates} expected")
    if e.max_candidates is not None:
        checks["max_candidates"] = (n <= e.max_candidates, f"{n} candidates, at most {e.max_candidates} expected")

    if e.sorted_by_score:
        ranks_ok = [c.rank for c in a.candidates] == list(range(1, n + 1))
        scores_ok = all(x.score >= y.score for x, y in zip(a.candidates, a.candidates[1:], strict=False))
        checks["sorted_by_score"] = (
            ranks_ok and scores_ok,
            f"ranks in order: {ranks_ok}; scores never rise: {scores_ok}",
        )

    if e.constraint_mentions:
        constraints = " ".join(a.interpretation.constraints)
        absent = [f"{v:g}" for v in e.constraint_mentions if not mentions_number(constraints, v)]
        checks["constraint_mentions"] = (
            not absent,
            f"constraints don't name {', '.join(absent)}" if absent else "named",
        )

    def text_check(name: str, text: str, wanted: list[str], every: bool) -> None:
        found = [w for w in wanted if w.casefold() in text.casefold()]
        ok = len(found) == len(wanted) if every else bool(found)
        checks[name] = (ok, f"found {found} of {wanted}")

    if e.not_evaluated_mentions:
        text_check("not_evaluated_mentions", " ".join(a.interpretation.not_evaluated), e.not_evaluated_mentions, True)
    if e.summary_mentions:
        text_check("summary_mentions", a.summary, e.summary_mentions, True)
    if e.summary_mentions_any:
        text_check("summary_mentions_any", a.summary, e.summary_mentions_any, False)

    if e.reasoning_must_not_match:
        claims = [s for text in (a.summary, *(c.reasoning for c in a.candidates)) for s in sentences(text)]
        claims = [s for s in claims if not DISCLAIMER.search(s)]
        hits = [p for p in e.reasoning_must_not_match if any(re.search(p, s, re.IGNORECASE) for s in claims)]
        checks["reasoning_must_not_match"] = (not hits, f"matched {hits}" if hits else "no claims")

    if e.no_forest_wording:
        text = answer_text(a)
        forest = bool(FOREST.search(text))
        dense = "dense veg" in text.lower().replace("_", " ")
        checks["no_forest_wording"] = (not forest and dense, f"says forest: {forest}; says dense vegetation: {dense}")

    if e.names_empty_step:
        emptied = next((s for s in run.steps if s.result_count == 0), None)
        if emptied is None:
            checks["names_empty_step"] = (False, "no step left an empty cell set")
        else:
            words = STEP_WORDS.get(emptied.tool, (emptied.tool,))
            ok = any(w in a.summary.lower() for w in words)
            checks["names_empty_step"] = (ok, f"{emptied.tool} emptied the set; summary names it: {ok}")

    if e.similarity_reference is not None:
        want = e.similarity_reference.casefold()
        used = [
            str(s.input.get("reference_site", "")) for s in run.steps if s.tool == "find_similar" and s.error is None
        ]
        ok = any(u.casefold() == want for u in used)
        checks["similarity_reference"] = (ok, f"find_similar references: {used or 'none'}")
        no_sim = [c.cell_id for c in a.candidates if c.evidence.similarity is None]
        checks["similarity_evidence"] = (
            bool(a.candidates) and not no_sim,
            f"without similarity: {', '.join(no_sim)}" if no_sim else f"{n} candidates with similarity",
        )
    return checks


# ---------------------------------------------------------------- recall@10


def store_top_10(spec: CaseSpec, store: Store) -> list[str]:
    """The 10 best cells for the case, found without the agent: its area and limits in DuckDB, then its weights."""
    e = spec.expect
    ids = store.cells_within(area_cells(store, e.area), e.max, e.min)
    rows = store.cell_rows(ids)
    raw = {
        term: [rows[c][TERM_FIELDS[term][0]] for c in ids]
        for term, w in e.rank_weights.items()
        if w > 0 and term != "similarity"
    }
    return [c for c, _, _ in score_cells(ids, raw, e.rank_weights)[: t.MAX_CANDIDATES]] if raw else []


def recall_at_10(spec: CaseSpec, run: EvalRun, store: Store) -> float | None:
    """The share of the store's 10 best cells the agent returned; None when it isn't defined for the case."""
    e = spec.expect
    if e.area is None or e.similarity_reference is not None or run.answer is None:
        return None
    top = store_top_10(spec, store)
    if not top:
        return None
    returned = {c.cell_id for c in run.answer.candidates}
    return round(sum(c in returned for c in top) / len(top), 4)


# ---------------------------------------------------------------- the pydantic_evals evaluator


@dataclass
class ScoutChecks(Evaluator[str, EvalRun, CaseSpec]):
    """Runs the shared and per-case checks; each becomes a named assertion in the report."""

    store: Store

    def evaluate(self, ctx: EvaluatorContext[str, EvalRun, CaseSpec]) -> dict[str, Any]:
        run, spec = ctx.output, ctx.metadata
        checks = shared_checks(run, self.store) | case_checks(spec, run, self.store)
        out: dict[str, Any] = {name: EvaluationReason(value=ok, reason=why) for name, (ok, why) in checks.items()}
        recall = recall_at_10(spec, run, self.store)
        if recall is not None:
            ctx.metrics["recall_at_10"] = recall  # reported, not gated (SPEC.md, Evals)
        return out
