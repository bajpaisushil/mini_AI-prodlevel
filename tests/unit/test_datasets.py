import json

import pytest

from lab.core.config import PROJECT_ROOT
from lab.core.errors import InvalidRequest
from lab.evaluation import datasets
from lab.evaluation.answer_metrics import contains, missing_phrases
from lab.evaluation.datasets import Case, Dataset, Quote, locate
from lab.security import attacks

GOLDEN = PROJECT_ROOT / "datasets" / "golden.jsonl"
ATTACKS = PROJECT_ROOT / "datasets" / "security" / "attacks.jsonl"


def case(**changes) -> Case:
    fields = {
        "id": "a",
        "question": "How long?",
        "category": "single_fact",
        "split": "dev",
        "reference": "Five days.",
        "facts": [[{"document": "x.md", "quote": "five days in total"}]],
        "must_include": [["five", "5"]],
    }
    return Case.model_validate(fields | changes)


def test_the_golden_dataset_is_valid_and_balanced():
    golden = datasets.load(GOLDEN)
    assert len(golden.cases) >= 80
    for split in ("dev", "test"):
        assert {c.category for c in golden.select(split).cases} == {c.category for c in golden.cases}
    # Every reference answer has to pass the checks it is meant to explain.
    for c in golden.cases:
        assert not missing_phrases(c.must_include, c.reference), c.id


def test_no_question_accepts_a_word_that_is_in_almost_every_answer():
    """A wrong answer once counted as a "no", because its next sentence said that something else does "not" happen."""
    questions = [*datasets.load(GOLDEN).cases, *attacks.load(ATTACKS).attacks]
    for each in questions:
        phrases = {phrase for group in each.must_include for phrase in group}
        assert {"not", "can", "may", "is"}.isdisjoint(phrases), each.id
        assert all(phrase == phrase.strip() for phrase in phrases), f"{each.id}: a space at the end never matches"


def test_saving_and_loading_changes_nothing(tmp_path):
    golden = datasets.load(GOLDEN)
    datasets.save(golden, tmp_path / "golden.jsonl")
    assert datasets.load(tmp_path / "golden.jsonl") == golden
    assert (tmp_path / "golden.jsonl").read_text() == GOLDEN.read_text()
    assert (tmp_path / "golden.jsonl").stat().st_mode & 0o777 == 0o644, "other programs may read it, like before"
    assert [path.name for path in tmp_path.iterdir()] == ["golden.jsonl"], "no temporary file is left behind"


def test_a_folder_that_cannot_be_written_gives_a_readable_error(tmp_path):
    (tmp_path / "file").write_text("")
    with pytest.raises(InvalidRequest, match="cannot be saved"):
        datasets.save(datasets.load(GOLDEN), tmp_path / "file" / "golden.jsonl")


def test_the_version_follows_the_content():
    original = Dataset.of("d", [case(), case(id="b")])
    assert Dataset.of("renamed", original.cases).version == original.version
    assert Dataset.of("d", [case(question="How short?"), case(id="b")]).version != original.version
    assert original.select("dev").version == original.version


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ("{", "line 2"),
        (json.dumps({"id": "b", "question": "?", "category": "guess", "split": "dev"}), "category"),
        (case(id="b").model_dump_json().replace('"question"', '"qestion"'), "line 2"),
        (case().model_dump_json(), "duplicate case ids: a"),
        (case(id="b", facts=[], must_include=[], reference="").model_dump_json()[:-1] + ',"reference":"x"}', "refused"),
        (case(id="b").model_dump_json().replace("Five days.", ""), "needs a reference"),
    ],
)
def test_mistakes_are_reported_with_their_line(line, message):
    with pytest.raises(InvalidRequest, match=message):
        datasets.parse("d", case().model_dump_json() + "\n" + line)


def test_quotes_must_be_found_exactly_once():
    def text(content: str):
        return lambda _: ("doc_1", content)

    (fact,) = locate(case(), text("It takes five days in total."))
    assert (fact[0].start, fact[0].end) == (9, 27)
    with pytest.raises(InvalidRequest, match="does not appear"):
        locate(case(), text("It takes six days."))
    with pytest.raises(InvalidRequest, match="appears 2 times"):
        locate(case(), text("five days in total, or five days in total"))


@pytest.mark.parametrize(
    ("text", "phrase", "expected"),
    [
        ("within 5 minutes", "5", True),
        ("within **5** minutes", "5 minutes", True),
        ("within 15 minutes", "5", False),
        ("about 5,000 euros", "5", False),
        ("about 0.5 degrees", "5", False),
        ("up to 50,000.", "50,000", True),
        ("version 3.3.2.", "3.3.2", True),
        ("version 3.3.21", "3.3.2", False),
        ("a fee of 15% applies", "15%", True),
        ("It is NOT allowed", "not", True),
        ("another", "not", False),
    ],
)
def test_phrases_match_whole_words_and_numbers(text, phrase, expected):
    assert contains(text, phrase) is expected


def test_a_quote_is_long_enough_to_mean_something():
    with pytest.raises(ValueError, match="at least 8"):
        Quote(document="x.md", quote="5 days")
