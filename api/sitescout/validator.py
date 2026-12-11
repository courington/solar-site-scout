"""The output validator (SPEC.md, Agent and Tools): re-check an answer against this run and the store.

The model writes an AgentAnswer: cell ids and reasoning, no numbers. Four checks, each a Failure with a reason
the model can act on:
  unknown_id   a candidate's cell_id didn't come from rank_cells or describe_cells in this run
  constraint   a candidate breaks a constraint stated in interpretation.constraints
  reasoning    a number or date in a candidate's reasoning isn't in its evidence
  caveat       caveats lack the screening-only caveat

validate_output() is registered on the agent. The first failing answer raises ModelRetry with every reason; a
second failing answer is returned with the failing candidates removed, the caveat added, and a caveat saying
what was removed and why. build_answer() then turns the picks into the run's SiteScoutAnswer, attaching each
candidate's evidence (re-read from the store) and rank score, so the model never copies a number.
"""

import json
import operator
import re
from dataclasses import dataclass
from typing import Any

import logfire
from pydantic_ai import ModelRetry, RunContext

from sitescout.models import SCREENING_CAVEAT, AgentAnswer, Candidate, CandidatePick, CellEvidence, SiteScoutAnswer
from sitescout.thresholds import FLAT_MAX_DEG
from sitescout.tools import ScoutDeps, evidence

TOLERANCE = 1e-9


@dataclass(frozen=True)
class Failure:
    kind: str  # unknown_id, constraint, reasoning or caveat
    cell_id: str | None  # None for a failure of the whole answer
    message: str


# ---------------------------------------------------------------- constraints

# Phrases for each evidence field a constraint can name, most specific first
FIELD_PATTERNS = (
    ("terrain.slope_p90_deg", r"slope_p90_deg|slope\s*p90|slope"),
    ("terrain.flat_fraction", r"flat_fraction|flat\s+fraction|flat"),
    ("terrain.south_fraction", r"south_fraction|south[\s-]+(?:facing\s+)?fraction|south"),
    ("vegetation.dense_veg_fraction", r"dense_veg_fraction|dense\s+veg\w*"),
    (
        "development.dev_distance_km",
        r"dev_distance_km|dev\w*\s+distance|distance\s+to\s+(?:a\s+)?lit\s+area|of\s+(?:existing\s+)?development|development|lit\s+area",
    ),
)
OPERATORS = (
    (r"<=|≤|=<|\bunder\b|\bbelow\b|\bat\s+most\b|\bwithin\b|\bno\s+more\s+than\b|<", "<="),
    (r">=|≥|=>|\bat\s+least\b|\bover\b|\babove\b|\bno\s+less\s+than\b|>", ">="),
)
NUMBER = r"(-?\d+(?:\.\d+)?)"


def parse_constraint(text: str) -> list[tuple[str, str, float]]:
    """(evidence field, '<=' or '>=', value) for each clause naming a known field, operator and number.

    Clauses split on 'and', ';' and ','. A clause that names no known field (an area, a similarity search)
    gives nothing, so it isn't checked.
    """
    out = []
    for clause in re.split(r"\band\b|;|,", text.lower()):
        field = next((f for f, pat in FIELD_PATTERNS if re.search(pat, clause)), None)
        if field is None:
            continue
        for op_pat, op in OPERATORS:
            m = re.search(rf"(?:{op_pat})\s*{NUMBER}", clause)
            if m:
                out.append((field, op, float(m.group(1))))
                break
    return out


def field_value(ev: dict[str, Any], path: str) -> Any:
    group, name = path.split(".")
    return ev[group][name]


# ---------------------------------------------------------------- numbers in reasoning

CELL_ID = re.compile(r"\b\d+[UD]_\d+[LR]\b")
ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
REASONING_NUMBER = re.compile(r"(?<![A-Za-z0-9_.])-?\d+(?:\.\d+)?%?")


def numbers_in(value: Any) -> list[float]:
    if isinstance(value, bool) or value is None:
        return []
    if isinstance(value, int | float):
        return [float(value)]
    if isinstance(value, dict):
        return [n for v in value.values() for n in numbers_in(v)]
    return []


def strings_in(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in strings_in(v)]
    return []


def matches(token: str, allowed: list[float]) -> bool:
    """Whether a number written in reasoning equals an allowed value at the precision it was written."""
    percent = token.endswith("%")
    text = token.rstrip("%")
    x = float(text)
    places = len(text.split(".")[1]) if "." in text else 0
    for v in allowed:
        if abs(round(v, places) - x) < TOLERANCE:
            return True
        if percent and abs(round(v * 100, places) - x) < TOLERANCE:
            return True
    return False


def reasoning_failures(c: Candidate, ev: dict[str, Any], constraint_values: list[float]) -> list[str]:
    """Numbers and dates in the reasoning that aren't in the candidate's evidence, rank or score."""
    text = c.reasoning.replace("\u2212", "-")  # a typographic minus sign
    dates = set(ISO_DATE.findall(text))
    known_dates = set(strings_in(ev))
    bad = sorted(d for d in dates if d not in known_dates)
    text = ISO_DATE.sub(" ", CELL_ID.sub(" ", text))
    score = [c.score] if c.score is not None else []
    allowed = [*numbers_in(ev), *score, float(c.rank), FLAT_MAX_DEG, *constraint_values]
    bad += [tok for tok in REASONING_NUMBER.findall(text) if not matches(tok, allowed)]
    return bad


# ---------------------------------------------------------------- the picks as candidates


def candidates(deps: ScoutDeps, picks: list[CandidatePick]) -> list[Candidate]:
    """The picks this run's tools returned, as candidates with stored evidence and rank scores, best first.

    Cells rank_cells scored come first, by score and then cell_id; cells only describe_cells returned follow in
    the model's order. A cell picked twice counts once; a cell the tools never returned is left out.
    """
    reasons = {}
    for p in picks:
        if p.cell_id in deps.returned:
            reasons.setdefault(p.cell_id, p.reasoning)
    scored = sorted((c for c in reasons if c in deps.ranked_scores), key=lambda c: (-deps.ranked_scores[c], c))
    ordered = scored + [c for c in reasons if c not in deps.ranked_scores]
    rows = deps.store.cell_rows(ordered)
    return [
        Candidate(
            rank=i,
            cell_id=c,
            score=deps.ranked_scores.get(c),
            reasoning=reasons[c],
            evidence=stored_evidence(deps, rows[c], deps.returned[c]),
        )
        for i, c in enumerate(ordered, start=1)
    ]


def stored_evidence(deps: ScoutDeps, row: dict[str, Any], returned: CellEvidence) -> CellEvidence:
    """A cell's evidence re-read from the store, with the similarity the tool gave (the store has none)."""
    return evidence(deps.store, row, None, None).model_copy(update={"similarity": returned.similarity})


# ---------------------------------------------------------------- the checks


def check_answer(deps: ScoutDeps, answer: AgentAnswer) -> list[Failure]:
    """Every failure in the answer; an empty list means it passes."""
    failures: list[Failure] = [
        Failure(
            "unknown_id",
            p.cell_id,
            f"Candidate {p.cell_id} did not come from rank_cells or describe_cells in this run; "
            "use only cells those tools returned.",
        )
        for p in answer.candidates
        if p.cell_id not in deps.returned
    ]
    constraints = [p for text in answer.interpretation.constraints for p in parse_constraint(text)]
    constraint_values = [v for _, _, v in constraints]

    for c in candidates(deps, answer.candidates):
        stored_ev = c.evidence.model_dump(mode="json")
        for path, op, limit in constraints:
            value = field_value(stored_ev, path)
            ok = value is not None and getattr(operator, "le" if op == "<=" else "ge")(
                value, limit + (TOLERANCE if op == "<=" else -TOLERANCE)
            )
            if not ok:
                name = path.split(".")[1]
                failures.append(
                    Failure(
                        "constraint",
                        c.cell_id,
                        f"Candidate {c.cell_id} breaks the constraint '{name} {op} {limit:g}' ({name} is {value}); "
                        "drop it or state the constraint that was applied.",
                    )
                )
        bad = reasoning_failures(c, stored_ev, constraint_values)
        if bad:
            failures.append(
                Failure(
                    "reasoning",
                    c.cell_id,
                    f"Candidate {c.cell_id}'s reasoning has {', '.join(bad)}, which is not in its evidence; "
                    "quote only numbers and dates from its evidence.",
                )
            )

    if SCREENING_CAVEAT not in answer.caveats:
        failures.append(Failure("caveat", None, f'caveats must include this sentence exactly: "{SCREENING_CAVEAT}"'))
    return failures


def trim(answer: AgentAnswer, failures: list[Failure]) -> AgentAnswer:
    """The answer without its failing candidates, with the screening caveat and a caveat naming what was removed."""
    removed = sorted({f.cell_id for f in failures if f.cell_id is not None})
    caveats = list(answer.caveats)
    if SCREENING_CAVEAT not in caveats:
        caveats.append(SCREENING_CAVEAT)
    if removed:
        kinds = sorted({f.kind for f in failures if f.cell_id is not None})
        caveats.append(
            f"{len(removed)} candidate(s) removed ({', '.join(removed)}) because they failed the evidence check "
            f"twice ({', '.join(kinds)})."
        )
    return answer.model_copy(
        update={"candidates": [c for c in answer.candidates if c.cell_id not in removed], "caveats": caveats}
    )


async def validate_output(ctx: RunContext[ScoutDeps], answer: AgentAnswer) -> AgentAnswer:
    """The agent's output validator: retry once with the reasons, then trim."""
    failures = check_answer(ctx.deps, answer)
    if not failures:
        return answer
    if ctx.deps.validator_retries == 0:
        ctx.deps.validator_retries += 1
        raise ModelRetry("The answer failed the evidence check:\n- " + "\n- ".join(f.message for f in failures))
    trimmed = trim(answer, failures)
    ctx.deps.validator_trimmed = sorted({f.cell_id for f in failures if f.cell_id is not None})
    logfire.warn(
        "output validator trimmed the answer",
        removed=json.dumps(ctx.deps.validator_trimmed),
        reasons=json.dumps([f.message for f in failures]),
    )
    return trimmed


def build_answer(deps: ScoutDeps, answer: AgentAnswer) -> SiteScoutAnswer:
    """The run's answer: each pick with its stored evidence and rank score.

    Ranks count the candidates the validator trimmed, so a trimmed answer keeps the remaining candidates' ranks.
    """
    trimmed = [CandidatePick(cell_id=c, reasoning="") for c in deps.validator_trimmed if c in deps.returned]
    kept = {p.cell_id for p in answer.candidates}
    return SiteScoutAnswer(
        interpretation=answer.interpretation,
        candidates=[c for c in candidates(deps, [*answer.candidates, *trimmed]) if c.cell_id in kept],
        summary=answer.summary,
        caveats=answer.caveats,
    )
