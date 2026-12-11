"""The output validator (SPEC.md, Agent and Tools): re-check an answer against this run and the store.

Five checks, each a Failure with a reason the model can act on:
  unknown_id   a candidate's cell_id didn't come from rank_cells or describe_cells in this run
  evidence     a candidate's evidence (re-read from the store) or rank score differs from what the tools gave
  constraint   a candidate breaks a constraint stated in interpretation.constraints
  reasoning    a number or date in a candidate's reasoning isn't in its evidence
  caveat       caveats lack the screening-only caveat

validate_output() is registered on the agent. The first failing answer raises ModelRetry with every reason; a
second failing answer is returned with the failing candidates removed, the caveat added, and a caveat saying
what was removed and why.
"""

import json
import operator
import re
from dataclasses import dataclass
from typing import Any

import logfire
from pydantic_ai import ModelRetry, RunContext

from sitescout.models import SCREENING_CAVEAT, Candidate, SiteScoutAnswer
from sitescout.thresholds import FLAT_MAX_DEG
from sitescout.tools import ScoutDeps, evidence

TOLERANCE = 1e-9


@dataclass(frozen=True)
class Failure:
    kind: str  # unknown_id, evidence, constraint, reasoning or caveat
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
    """Numbers and dates in the reasoning that aren't in the candidate's evidence."""
    text = c.reasoning.replace("\u2212", "-")  # a typographic minus sign
    dates = set(ISO_DATE.findall(text))
    known_dates = set(strings_in(ev))
    bad = sorted(d for d in dates if d not in known_dates)
    text = ISO_DATE.sub(" ", CELL_ID.sub(" ", text))
    allowed = [*numbers_in(ev), c.score, float(c.rank), FLAT_MAX_DEG, *constraint_values]
    bad += [tok for tok in REASONING_NUMBER.findall(text) if not matches(tok, allowed)]
    return bad


# ---------------------------------------------------------------- the checks


def first_difference(ours: Any, stored: Any, path: str = "") -> tuple[str, Any, Any] | None:
    if isinstance(stored, dict) and isinstance(ours, dict):
        for k in stored:
            d = first_difference(ours.get(k), stored[k], f"{path}.{k}" if path else k)
            if d:
                return d
        return None
    if isinstance(stored, float) and isinstance(ours, int | float) and not isinstance(ours, bool):
        return None if abs(ours - stored) < TOLERANCE else (path, ours, stored)
    return None if ours == stored else (path, ours, stored)


def check_answer(deps: ScoutDeps, answer: SiteScoutAnswer) -> list[Failure]:
    """Every failure in the answer; an empty list means it passes."""
    failures: list[Failure] = []
    constraints = [p for text in answer.interpretation.constraints for p in parse_constraint(text)]
    constraint_values = [v for _, _, v in constraints]
    rows = deps.store.cell_rows([c.cell_id for c in answer.candidates if c.cell_id in deps.returned])

    for c in answer.candidates:
        returned = deps.returned.get(c.cell_id)
        if returned is None:
            failures.append(
                Failure(
                    "unknown_id",
                    c.cell_id,
                    f"Candidate {c.cell_id} did not come from rank_cells or describe_cells in this run; "
                    "use only cells those tools returned.",
                )
            )
            continue
        stored = evidence(deps.store, rows[c.cell_id], None, None).model_copy(
            update={"similarity": returned.similarity}
        )
        stored_ev = stored.model_dump(mode="json")
        diff = first_difference(c.evidence.model_dump(mode="json"), stored_ev)
        if diff:
            path, ours, theirs = diff
            failures.append(
                Failure(
                    "evidence",
                    c.cell_id,
                    f"Candidate {c.cell_id}'s evidence differs from the store at {path} (answer {ours}, store {theirs}); "
                    "copy evidence exactly from rank_cells or describe_cells.",
                )
            )
        ranked = deps.ranked_scores.get(c.cell_id)
        if ranked is not None and abs(ranked - c.score) > TOLERANCE:
            failures.append(
                Failure(
                    "evidence",
                    c.cell_id,
                    f"Candidate {c.cell_id}'s score is {c.score}, but rank_cells gave {ranked}; copy the score exactly.",
                )
            )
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
        bad = reasoning_failures(c, stored_ev | {"score": c.score}, constraint_values)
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


def trim(answer: SiteScoutAnswer, failures: list[Failure]) -> SiteScoutAnswer:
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


async def validate_output(ctx: RunContext[ScoutDeps], answer: SiteScoutAnswer) -> SiteScoutAnswer:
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
