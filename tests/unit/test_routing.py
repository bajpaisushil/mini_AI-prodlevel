import pytest

from lab.core.config import GeneratorSpec, ModelRegistry
from lab.core.errors import InferenceFailed
from lab.core.types import Chunk, Hit
from lab.routing.policy import RoutingPolicy, Rule
from lab.routing.router import Router, decide
from tests.fakes import FakeModels

REGISTRY = ModelRegistry(
    generators={
        "big": GeneratorSpec(min_ram_gb=16, prompt_tokens_per_s=100),
        "small": GeneratorSpec(min_ram_gb=4, prompt_tokens_per_s=1000),
    },
    embedders={},
)
RULE = Rule(name="easy", model="small", max_words=8, min_top_score=0.7, max_documents=2, none_of=("and", "compare"))
POLICY = RoutingPolicy(rules=(RULE,))


def hits(*scores, documents=1):
    return [
        Hit(
            chunk=Chunk(id=str(n), document_id=str(n % documents), ordinal=n, start=0, end=1, text="x"),
            document_title="T",
            dense_score=score,
        )
        for n, score in enumerate(scores)
    ]


def choose(question, sources, policy=POLICY, prompt_chars=8000):
    return decide(policy, "big", REGISTRY, question, sources, prompt_chars)


def test_every_condition_must_hold():
    easy = choose("How long is parental leave?", hits(0.8, 0.5))
    assert (easy.model, easy.rule) == ("small", "easy") and "18 s earlier" in easy.reason
    assert easy.signals == {
        "words": 5,
        "top_score": 0.8,
        "documents": 1,
        "numbers": 0,
        "versions": 1,
        "prompt_tokens": 2000,
    }

    for question, sources in [
        ("How long is parental leave for somebody who joined last year?", hits(0.8)),
        ("How long is parental leave?", hits(0.6)),
        ("How long is parental leave?", hits(0.8, 0.7, 0.6, documents=3)),
        ("Compare parental and sick leave", hits(0.8)),
        ("How long is parental leave?", []),
    ]:
        assert choose(question, sources).model == "big", question


def test_numbers_and_outdated_versions_can_keep_a_question_from_the_small_model():
    policy = RoutingPolicy(rules=(Rule(name="plain", model="small", max_numbers=0, max_versions=1),))
    one, two = hits(0.8, 0.7, documents=2)
    others = [one, two.model_copy(update={"document_title": "Handbook"})]
    versions = [
        one.model_copy(update={"document_title": "Travel Policy 2025"}),
        two.model_copy(update={"document_title": "Travel policy 2026"}),
    ]
    easy = choose("How high is the meal allowance?", others, policy)
    assert easy.model == "small" and easy.reason.startswith("plain (0 numbers, 1 version of each document")
    assert choose("How high is the meal allowance?", versions, policy).model == "big"
    assert choose("I worked from 21:00 to 1:00. How much is that?", others, policy).signals["numbers"] == 2
    assert choose("What do 1,500 sensors cost?", others, policy).model == "big"
    assert choose("Does the TN-4 work at -20 °C?", others, policy).model == "big"
    assert choose("Who leads the response to a SEV1, and what does E-2003 mean?", others, policy).model == "small"


def test_a_small_saving_is_not_worth_the_risk():
    policy = RoutingPolicy(rules=(RULE.model_copy(update={"min_saving_s": 2}),))
    assert choose("How long is parental leave?", hits(0.8), policy).model == "small"
    assert choose("How long is parental leave?", hits(0.8), policy, prompt_chars=400).model == "big"


def test_a_model_that_nobody_measured_is_not_called_fast():
    unknown = ModelRegistry(
        generators={**REGISTRY.generators, "small": GeneratorSpec(min_ram_gb=4)},
        embedders={},
    )
    question, sources = "How long is parental leave?", hits(0.8)
    assert "earlier" not in decide(POLICY, "big", unknown, question, sources, 8000).reason
    saving = RoutingPolicy(rules=(RULE.model_copy(update={"min_saving_s": 2}),))
    assert decide(saving, "big", unknown, question, sources, 8000).model == "big"


@pytest.fixture
def models():
    return FakeModels()


def router(models, memory_gb=32.0):
    return Router(POLICY, "big", models, REGISTRY, memory_gb, {})


def test_a_missing_model_is_replaced(models):
    models.missing.add("small")
    route = router(models).choose("How long is parental leave?", hits(0.8), 8000)
    assert (route.model, route.fallback_from) == ("big", "small") and "not installed" in route.reason


def test_a_model_that_does_not_fit_into_memory_is_not_tried(models):
    route = router(models, memory_gb=8).choose("Compare parental and sick leave", hits(0.8), 8000)
    assert (route.model, route.fallback_from) == ("small", "big") and "needs 16 GB" in route.reason


def test_a_broken_model_is_left_alone_for_a_while(models, monkeypatch):
    failing = router(models)
    route = failing.choose("Compare parental and sick leave", hits(0.8), 8000)
    assert route.model == "big"
    assert failing.fallback(route, InferenceFailed("crashed"), ["big"]).model == "small"
    assert failing.choose("Compare parental and sick leave", hits(0.8), 8000).fallback_from == "big"

    monkeypatch.setattr("lab.routing.router.time.monotonic", lambda: 1e12)
    assert failing.choose("Compare parental and sick leave", hits(0.8), 8000).model == "big"


def test_without_an_alternative_the_error_is_reported(models):
    models.missing.add("small")
    only = router(models)
    route = only.choose("Compare parental and sick leave", hits(0.8), 8000)
    with pytest.raises(InferenceFailed, match="crashed"):
        only.fallback(route, InferenceFailed("crashed"), ["big"])


def test_two_slow_models_do_not_take_turns_for_ever(models, monkeypatch):
    """A model that needs five minutes to fail is considered healthy again when the other one has failed too."""
    slow = router(models)
    route = slow.choose("Compare parental and sick leave", hits(0.8), 8000)
    second = slow.fallback(route, InferenceFailed("timeout"), ["big"])
    monkeypatch.setattr("lab.routing.router.time.monotonic", lambda: 1e12)
    with pytest.raises(InferenceFailed):
        slow.fallback(second, InferenceFailed("timeout"), ["big", "small"])
