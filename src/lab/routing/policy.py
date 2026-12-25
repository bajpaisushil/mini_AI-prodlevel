"""When to use another model than the pipeline's own. Policies are files in config/routing."""

from pydantic import Field

from lab.core.config import Frozen


class Rule(Frozen):
    """Applies when every condition that is set holds."""

    name: str
    model: str
    max_words: int | None = Field(default=None, ge=1)
    min_top_score: float | None = None
    """Similarity of the best match. A clear match means the answer is probably stated in one place."""
    max_documents: int | None = Field(default=None, ge=1)
    """Sources from many documents often have to be compared or combined."""
    none_of: tuple[str, ...] = ()
    """Words that suggest a comparison, a condition or several questions in one."""
    max_numbers: int | None = Field(default=None, ge=0)
    """Numbers in the question. Usually something has to be worked out with them."""
    max_versions: int | None = Field(default=None, ge=1)
    """Documents among the sources whose titles differ only in their numbers, such as the policies of two years. One has
    to notice which of them is valid."""
    min_saving_s: float | None = None
    """How much earlier the answer must start, going by the speeds in config/models.yaml."""


class RoutingPolicy(Frozen):
    description: str = ""
    rules: tuple[Rule, ...] = Field(min_length=1)
    """The first rule that applies decides. If none does, the pipeline's own model answers."""

    @property
    def models(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(rule.model for rule in self.rules))
