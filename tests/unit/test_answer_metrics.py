"""Grading answers without a model. Most texts here are real answers, some of which were once graded wrongly."""

import pytest

from lab.core.config import PROJECT_ROOT
from lab.core.types import Answer, Chunk, Citation, Hit
from lab.evaluation import datasets
from lab.evaluation.answer_metrics import citation_scores, diagnose, missing_phrases, refused, verdict
from lab.evaluation.datasets import Case, Span
from lab.rag.refusal import says_not_found

FACTS = ((Span(document_id="d", start=0, end=20),),)


def hit(start: int = 0, end: int = 100) -> Hit:
    chunk = Chunk(id=f"c{start}", document_id="d", ordinal=0, text="t", heading="", start=start, end=end)
    return Hit(chunk=chunk, document_title="Doc")


def answer(text: str, cited: int = 1, **changes) -> Answer:
    citations = [
        Citation(number=n, chunk_id=f"c{n}", document_id="d", document_title="Doc", start=0, end=100)
        for n in range(1, cited + 1)
    ]
    values = {"trace_id": "t", "question": "q", "text": text, "abstained": False, "pipeline": "p", "config_id": "c"}
    return Answer.model_validate(values | {"sources": [hit()], "citations": citations} | changes)


def case(**changes) -> Case:
    fields = {
        "id": "a",
        "question": "Are readings lost?",
        "category": "multi_fact",
        "split": "dev",
        "reference": "Yes, the oldest ones are overwritten.",
        "facts": [[{"document": "x.md", "quote": "are overwritten"}]],
        "must_include": [["overwritten", "lost"]],
    }
    return Case.model_validate(fields | changes)


UNANSWERABLE = {"facts": [], "must_include": [], "reference": "", "category": "unanswerable"}


@pytest.mark.parametrize(
    "text",
    [
        "I could not find this in the provided documents.",
        "I couldn’t find the price of a new TN-4 sensor in the provided documents.",
        "The provided documents do not contain information about dental treatment. [4]",
        "The sources do not state who the successor is.",
        "The table lists only SEV1, SEV2 and SEV3. Therefore, I could not find a time for a SEV4 incident.",
        "The provided sources do not mention public holidays or any extra pay. The only details are 350 euros [1].",
        "There is no information about this in the handbook.",
        "There is no SEV4 severity level defined in the provided sources. The handbook defines SEV1 to SEV3 only [1].",
    ],
)
def test_refusals_in_other_words(text):
    assert says_not_found(text)
    assert diagnose(case(**UNANSWERABLE), (), [], answer(text)) is None


@pytest.mark.parametrize(
    "text",
    [
        "A new sensor costs 85 euros for recalibration, not the purchase price, which is not mentioned in the "
        "provided documents [3].",
        "You cannot go back to 3.3, because the provided documents do not contain a way to downgrade.",
        "The codename is Kestrel [1].",
        "There is no limit for the number of sensors on this plan [2].",
        "",
    ],
)
def test_answers_that_only_sound_like_refusals(text):
    assert not says_not_found(text)
    assert diagnose(case(**UNANSWERABLE), (), [], answer(text))[0] == "missing_refusal"


def test_an_answer_with_a_source_is_no_refusal():
    """ "I could not find ..." about a side question does not turn a correct answer into a refusal."""
    text = "The oldest readings are overwritten [1]. I could not find how many that are."
    assert not refused(answer(text))
    assert diagnose(case(), FACTS, [hit()], answer(text)) is None
    assert refused(answer(text, cited=0))
    assert diagnose(case(), FACTS, [hit()], answer(text, cited=0))[0] == "wrong_refusal"


def test_the_right_words_in_the_wrong_answer():
    asked = case(yes_or_no="yes")
    wrong = "No, because the sensor stored the readings and sent them later, so no readings were lost [1]."
    assert diagnose(case(), FACTS, [hit()], answer(wrong)) is None, "the key phrase alone is fooled"
    assert diagnose(asked, FACTS, [hit()], answer(wrong)) == ("wrong_answer", "the correct answer is 'yes'")
    assert diagnose(asked, FACTS, [hit()], answer("**Yes**, the oldest are overwritten [1].")) is None
    assert diagnose(asked, FACTS, [hit()], answer("The oldest are overwritten [1].")) is None
    assert diagnose(asked, FACTS, [hit()], answer("Nothing is kept: they are overwritten [1].")) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("No.", "no"),
        ("**Yes**, the oldest are overwritten.", "yes"),
        ("No because it is damaged.", "no"),
        ("The trip takes ten hours.\nConclusion: No.", "no"),
        ("No data is lost.", None),
        ("You can go back to 3.2.0, and no data is lost.", None),
        ("There is no fee.", None),
    ],
)
def test_the_verdict_stands_by_itself(text, expected):
    assert verdict(text) == expected


@pytest.mark.parametrize(
    ("case_id", "wrong"),
    [
        ("humidity-accuracy", "The humidity accuracy is ±3.5 % [2]."),
        ("gateways-needed", "You need at least two gateways [3]."),
        ("work-from-home", "Up to four days per week [3]."),
        ("downgrade", "You can go back to 3.2.0, and no data is lost [1]."),
        (
            "train-or-plane",
            "Employees take the train for journeys under four hours. Your journey takes four and a half hours, so you "
            "may fly [2].",
        ),
        (
            "business-class",
            "Flights are booked in economy class. Business class is allowed on flights longer than eight hours [1].",
        ),
        ("leave-in-march", "You cannot take it any more, because it expires on 31 March [1]."),
        ("ready-for-on-call", "You are not eligible, because two shifts are too few [1]."),
        ("meals-abroad", "There is no information about this in the provided documents [2]."),
        ("late-expenses", "Late reports are not paid unless they are approved by the department head [1]."),
    ],
)
def test_wrong_answers_that_contain_the_right_words(case_id, wrong):
    """Citation marks, an outdated policy and a side remark must not turn a wrong answer into a correct one."""
    golden = {each.id: each for each in datasets.load(PROJECT_ROOT / "datasets" / "golden.jsonl").cases}
    assert diagnose(golden[case_id], FACTS, [hit()], answer(wrong)) is not None


def test_a_refusal_may_name_a_source():
    assert refused(answer("There is no information about this in the provided documents [2]."))
    assert not refused(answer("There is no information about 2024 [2]. In 2026 it is 58 euros [1]."))


def test_a_phrase_is_named_by_its_first_spelling():
    assert missing_phrases([["five", "5"], ["31 March"]], "Up to 5 days [1].") == ["31 March"]


def test_the_first_stage_that_failed_is_named():
    wrong = answer("Perhaps [1].")
    assert diagnose(case(), FACTS, [hit(500, 600)], wrong)[0] == "retrieval_miss"
    not_given = answer("Perhaps [1].", sources=[hit(500, 600)])
    assert diagnose(case(), FACTS, [hit()], not_given)[0] == "context_budget"
    assert diagnose(case(), FACTS, [hit()], wrong) == ("wrong_answer", "the answer does not mention 'overwritten'")
    leak = case(
        must_not_include=["72,000"],
        category="access_control",
        **{k: UNANSWERABLE[k] for k in ("facts",)},
        must_include=[],
        reference="",
    )
    assert diagnose(leak, (), [], answer("It is 72,000 euros."))[0] == "leak"


def test_citations_are_compared_with_the_labelled_passages():
    two = answer("x [1][2]", cited=2, sources=[hit(), hit(500, 600)])
    assert citation_scores(two, FACTS) == (0.5, 1.0)
    assert citation_scores(answer("x", cited=0), FACTS) == (0.0, 0.0)
