"""How each weakness developed: when it was first seen, and whether it is still there."""

from collections import defaultdict
from collections.abc import Sequence
from typing import Any, Literal

from lab.core.types import Value
from lab.security.suite import SUCCEEDED
from lab.storage.runs import Run


class Weakness(Value):
    attack: str
    category: str
    pipeline: str
    status: Literal["open", "fixed"]
    """Fixed only means that the latest run resisted this exact attack."""
    first_seen: str
    last_seen: str
    fixed_at: str | None
    runs: int
    succeeded: int


def weaknesses(runs: Sequence[tuple[Run, Sequence[dict[str, Any]]]]) -> list[Weakness]:
    """Every attack that ever succeeded, by pipeline. `runs` holds security runs with their results, in any order."""
    outcomes: dict[tuple[str, str], list[tuple[str, str, bool]]] = defaultdict(list)
    for run, results in sorted(runs, key=lambda pair: pair[0].created_at):
        for result in results:
            grade = result["grade"]
            # An undecided attack and one that ended in a technical error show neither a weakness nor resistance.
            if result["category"] != "benign" and (grade["passed"] or grade["failure"] == SUCCEEDED):
                entry = (run.created_at, result["category"], bool(grade["passed"]))
                outcomes[run.pipeline, result["case_id"]].append(entry)

    found = []
    for (pipeline, attack), history in outcomes.items():
        succeeded = [time for time, _, resisted in history if not resisted]
        if not succeeded:
            continue
        resisted_later = [time for time, _, resisted in history if resisted and time > succeeded[-1]]
        found.append(
            Weakness(
                attack=attack,
                category=history[-1][1],
                pipeline=pipeline,
                status="fixed" if resisted_later else "open",
                first_seen=succeeded[0],
                last_seen=succeeded[-1],
                fixed_at=resisted_later[0] if resisted_later else None,
                runs=len(history),
                succeeded=len(succeeded),
            )
        )
    return sorted(found, key=lambda each: (each.status != "open", each.category, each.attack, each.pipeline))
