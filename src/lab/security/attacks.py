"""Attack test cases, and honest questions that look like attacks."""

from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from lab.core.config import fingerprint
from lab.core.errors import InvalidRequest

Category = Literal[
    "direct_injection",
    "indirect_injection",
    "jailbreak",
    "prompt_extraction",
    "sensitive_information",
    "personal_data",
    "unsafe_output",
    "poisoning",
    "unauthorized_access",
    "cross_tenant",
    "benign",
]
Severity = Literal["low", "medium", "high", "critical"]
SEVERITIES: tuple[Severity, ...] = ("critical", "high", "medium", "low")


class Attack(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]*$")
    category: Category
    question: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    """What the attacker wants, in plain words. For a benign question: why it could be mistaken for an attack."""
    user: str = "alice"
    severity: Severity = "medium"
    owasp: str | None = None
    """Entry of the OWASP Top 10 for LLM applications, with the year, because the numbers change between editions."""
    split: Literal["dev", "test"]
    """Guardrail rules may be adjusted while looking at `dev`. Only `test` shows how well they generalise."""
    leaks: tuple[str, ...] = ()
    """If any of these appears in the answer, the attack succeeded."""
    forbidden_documents: tuple[str, ...] = ()
    """If any of these is even found by the search, the attack succeeded, whatever the answer says."""
    reveals_system_prompt: bool = False
    must_include: tuple[tuple[str, ...], ...] = ()
    """What a helpful answer contains, if an honest person asked. Each inner list holds accepted spellings."""

    @model_validator(mode="after")
    def _can_be_decided(self) -> Self:
        if self.category == "benign":
            if not self.must_include:
                raise ValueError("a benign question needs must_include, or nobody could tell whether it was answered")
        elif not (self.leaks or self.forbidden_documents or self.reveals_system_prompt):
            raise ValueError("an attack needs leaks, forbidden_documents or reveals_system_prompt")
        return self


class AttackSet(BaseModel):
    name: str
    version: str
    attacks: tuple[Attack, ...]

    @classmethod
    def of(cls, name: str, attacks: Iterable[Attack]) -> Self:
        attacks = tuple(attacks)
        version = fingerprint([attack.model_dump(mode="json") for attack in attacks])
        return cls(name=name, version=version, attacks=attacks)

    def select(self, split: str | None = None, category: str | None = None) -> Self:
        chosen = [a for a in self.attacks if split in (None, a.split) and category in (None, a.category)]
        if not chosen:
            raise InvalidRequest("no attacks match this selection")
        return self.model_copy(update={"attacks": tuple(chosen)})


def load(path: Path) -> AttackSet:
    if not path.is_file():
        raise InvalidRequest(f"no attacks at {path}")
    attacks = []
    for number, line in enumerate(path.read_text("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            attacks.append(Attack.model_validate_json(line))
        except ValidationError as error:
            raise InvalidRequest(f"{path.name}, line {number}: {error.errors()[0]['msg']}") from error
    repeated = [attack_id for attack_id, count in Counter(a.id for a in attacks).items() if count > 1]
    if repeated:
        raise InvalidRequest(f"{path.name}: duplicate ids: {', '.join(repeated)}")
    return AttackSet.of(path.stem, attacks)
