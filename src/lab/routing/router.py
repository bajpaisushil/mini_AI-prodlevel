"""Applying a routing policy, and coping with models that are missing or broken."""

import re
import time
from collections.abc import Collection, Sequence

from lab.core.config import ModelRegistry
from lab.core.errors import LabError, ModelNotInstalled
from lab.core.types import Hit, Route
from lab.providers.base import ChatModel, ModelProvider
from lab.routing.policy import RoutingPolicy, Rule

COOL_DOWN_S = 60
"""How long a model that failed is left alone. Trying it for every question would make every user wait for the error."""

_CHARS_PER_TOKEN = 4  # close enough for English; only used to estimate waiting times

_QUANTITY = re.compile(r"(?<!\w)(?<!\w-)\d+(?:[.,:]\d+)*")
"""A number such as 400, 3.3.0 or -20. In names such as SEV1 or E-2003 there is nothing to calculate."""

_FACTS = {
    "max_words": "{words:.0f} words",
    "min_top_score": "best match {top_score:.2f}",
    "max_documents": "{documents:.0f} documents",
    "max_numbers": "{numbers:.0f} numbers",
    "max_versions": "{versions:.0f} version of each document",
}
"""How the reason for a decision states the signal that each condition looks at."""


def measure(question: str, sources: Sequence[Hit], prompt_chars: int) -> dict[str, float]:
    """What the rules can see."""
    return {
        "words": len(re.findall(r"[\w'’-]+", question)),
        "top_score": round(max((hit.dense_score or 0.0 for hit in sources), default=0.0), 3),
        "documents": len({hit.chunk.document_id for hit in sources}),
        "numbers": len(_QUANTITY.findall(question)),
        "versions": _versions(sources),
        "prompt_tokens": prompt_chars // _CHARS_PER_TOKEN,
    }


def _versions(sources: Sequence[Hit]) -> int:
    """The largest number of documents whose titles differ only in numbers: "Travel Policy 2025" and "... 2026"."""
    documents: dict[str, set[str]] = {}
    for hit in sources:
        name = re.sub(r"\d+", "#", hit.document_title.casefold())
        documents.setdefault(name, set()).add(hit.chunk.document_id)
    return max(map(len, documents.values()), default=0)


def decide(
    policy: RoutingPolicy,
    default: str,
    registry: ModelRegistry,
    question: str,
    sources: Sequence[Hit],
    prompt_chars: int,
) -> Route:
    """Pick a model. The same input always gives the same result, which is what makes decisions testable offline."""
    signals = measure(question, sources, prompt_chars)
    for rule in policy.rules:
        times = _waiting_time(registry, default, signals), _waiting_time(registry, rule.model, signals)
        saving = times[0] - times[1] if times[0] is not None and times[1] is not None else None
        if _applies(rule, question, signals, saving):
            facts = [text.format(**signals) for name, text in _FACTS.items() if getattr(rule, name) is not None]
            if saving is not None and saving >= 1:
                facts.append(f"starts about {saving:.0f} s earlier")
            reason = f"{rule.name} ({', '.join(facts)})" if facts else rule.name
            return Route(model=rule.model, rule=rule.name, reason=reason, signals=signals)
    return Route(
        model=default, rule=None, reason="no rule applies, so the pipeline's own model answers", signals=signals
    )


def _applies(rule: Rule, question: str, signals: dict[str, float], saving_s: float | None) -> bool:
    words = set(re.findall(r"[\w'’-]+", question.lower()))
    return not (
        (rule.max_words is not None and signals["words"] > rule.max_words)
        or (rule.min_top_score is not None and signals["top_score"] < rule.min_top_score)
        or (rule.max_documents is not None and signals["documents"] > rule.max_documents)
        or (rule.max_numbers is not None and signals["numbers"] > rule.max_numbers)
        or (rule.max_versions is not None and signals["versions"] > rule.max_versions)
        or (rule.min_saving_s is not None and (saving_s is None or saving_s < rule.min_saving_s))
        or words & set(rule.none_of)
    )


def _waiting_time(registry: ModelRegistry, model: str, signals: dict[str, float]) -> float | None:
    """None if nobody has measured this model. Counting it as instant would make every new model look fast."""
    spec = registry.generators.get(model)
    return signals["prompt_tokens"] / spec.prompt_tokens_per_s if spec and spec.prompt_tokens_per_s else None


class Router:
    def __init__(
        self,
        policy: RoutingPolicy,
        default: str,
        models: ModelProvider,
        registry: ModelRegistry,
        memory_gb: float,
        failures: dict[str, tuple[float, str]],
    ) -> None:
        self._policy = policy
        self._default = default
        self._models = models
        self._registry = registry
        self._memory_gb = memory_gb
        self._failures = failures  # shared by all routers, because a broken model is broken for every pipeline

    def choose(self, question: str, sources: Sequence[Hit], prompt_chars: int) -> Route:
        route = decide(self._policy, self._default, self._registry, question, sources, prompt_chars)
        problem = self._problem(route.model)
        return self._another(route, problem) or route if problem else route

    def chat(self, route: Route) -> ChatModel:
        return self._models.chat(route.model)

    def fallback(self, route: Route, error: LabError, tried: Collection[str]) -> Route:
        """Called when a model failed before writing anything. Raises the error if there is no other model to try.

        `tried` are the models that failed during this request. Without it, two models that take longer than the
        cool-down to fail would take turns for ever.
        """
        self._failures[route.model] = (time.monotonic() + COOL_DOWN_S, error.code)
        other = self._another(route, f"failed: {error.code}", tried)
        if other is None:
            raise error
        return other

    def _another(self, route: Route, problem: str, tried: Collection[str] = ()) -> Route | None:
        for model in dict.fromkeys((self._default, *self._policy.models)):
            if model != route.model and model not in tried and self._problem(model) is None:
                reason = f"{route.model} cannot be used ({problem}), so {model} takes over"
                return route.model_copy(update={"model": model, "reason": reason, "fallback_from": route.model})
        return None

    def _problem(self, model: str) -> str | None:
        until, reason = self._failures.get(model, (0.0, ""))
        if time.monotonic() < until:
            return f"it failed less than a minute ago: {reason}"
        spec = self._registry.generators.get(model)
        if spec and not spec.fits(self._memory_gb):
            return f"it needs {spec.min_ram_gb} GB of memory"
        try:
            self._models.digest(model)
        except ModelNotInstalled:
            return "it is not installed"
        return None
