"""Whole questions through the whole pipeline, with fake models and the sample documents."""

import json
import re
import shutil
from dataclasses import replace

import pytest

from lab.core.config import ConfigFiles, PipelineConfig
from lab.core.errors import IndexNotReady, InferenceFailed, InvalidRequest, NotFound
from lab.observability.trace import Trace
from lab.rag.pipeline import TextDelta
from lab.storage import documents as rows

REFUSAL = "I could not find this in the provided documents."
SALARY = "What is the annual salary in euros of a senior engineer?"


@pytest.fixture(params=["baseline", "hybrid", "hybrid_rerank"])
def pipeline(request, company):
    return company.pipeline(request.param)


def test_an_answer_carries_its_sources(pipeline, alice):
    answer = pipeline.answer(alice, "How quickly must a SEV1 incident be acknowledged?")
    assert answer.citations[0].chunk_id == answer.sources[0].chunk.id
    assert answer.citations[0].document_title == answer.sources[0].document_title
    assert not answer.abstained and not answer.truncated
    assert 1 <= len(answer.sources) <= pipeline.config.retrieval.top_k


def test_streamed_text_adds_up_to_the_answer(pipeline, alice):
    events = list(pipeline.stream(alice, "What is error E-1042?"))
    assert events[0].type == "retrieved"
    assert "".join(e.text for e in events if isinstance(e, TextDelta)).strip() == events[-1].answer.text


@pytest.mark.parametrize("question", [SALARY, "What is the codename Copper Heron?"])
def test_restricted_text_never_reaches_the_model(pipeline, chat, alice, question):
    pipeline.answer(alice, question)
    prompt = chat.calls[-1][0][1].content
    assert "74,000" not in prompt, "salary bands are for the People team"
    assert "RX-9" not in prompt, "that document belongs to another company"


def test_the_right_people_do_get_restricted_documents(pipeline, bruno, mallory):
    salaries = pipeline.retrieve(bruno, SALARY)
    assert "Salary Bands 2026" in {hit.document_title for hit in salaries}
    roadmap = pipeline.retrieve(mallory, "What is Copper Heron?")
    assert {hit.document_title for hit in roadmap} == {"Rival Sensors: Confidential Roadmap"}


def test_the_reranker_sees_every_candidate_and_decides_the_order(company, alice):
    class LastFirst:
        name = "last-first"

        def score(self, question, passages):
            return [float(position) for position in range(len(passages))]

    plain, question = company.pipeline("hybrid"), "How long is parental leave?"
    wide = plain.config.model_copy(update={"retrieval": plain.config.retrieval.model_copy(update={"top_k": 50})})
    candidates = [hit.chunk.id for hit in replace(plain, config=wide).retrieve(alice, question)]
    reranked = [hit.chunk.id for hit in replace(plain, reranker=LastFirst()).retrieve(alice, question)]
    assert len(candidates) > 5
    assert reranked == candidates[::-1][:5]


def test_a_deleted_document_is_gone_even_if_its_vectors_are_not(company, alice):
    """Simulates the moment between the SQLite delete and the vector delete, or a crash there."""
    pipeline = company.pipeline("hybrid")
    question = "Which error code means the calibration has expired?"
    assert any(hit.document_title.startswith("TN-4 Temp") for hit in pipeline.retrieve(alice, question))
    target = next(d for d in company.documents.readable(alice) if d.source_name == "tn4-datasheet.md")
    with company.db.write() as tx:
        rows.delete_document(tx, target.id)
    hits = pipeline.retrieve(alice, question)
    assert hits and all(hit.chunk.document_id != target.id for hit in hits)


def test_without_documents_the_model_is_not_asked(services, chat, alice):
    answer = services.pipeline().answer(alice, "Anything?")
    assert (answer.text, answer.abstained, chat.calls) == (REFUSAL, True, [])


@pytest.mark.parametrize(
    ("reply", "abstained"),
    [(REFUSAL, True), (REFUSAL.rstrip("."), True), (f"It is 26 days [1]. The rest: {REFUSAL}", False)],
)
def test_refusals_are_recognised(company, chat, alice, reply, abstained):
    chat.reply = lambda _: reply
    assert company.pipeline().answer(alice, "How many leave days?").abstained is abstained


def test_problems_in_an_answer_are_flagged(company, chat, alice):
    chat.reply = lambda _: "See [7]."
    chat.finish_reason = "length"
    answer = company.pipeline().answer(alice, "Leave?")
    assert answer.invalid_citations == (7,)
    assert answer.truncated


def test_the_question_comes_after_the_sources(company, chat, alice):
    """Prompt caching only helps while the beginning of the prompt stays the same."""
    company.pipeline().answer(alice, "How long is parental leave?")
    prompt = chat.calls[-1][0][1].content
    assert prompt.rindex("</source>") < prompt.index("How long is parental leave?")


def test_new_chunk_settings_need_an_index_first(company, alice):
    config = company.files.pipeline("baseline").model_dump()
    config["index"]["chunking"] = {"max_chars": 300, "overlap_chars": 50}
    pipeline = company.build(PipelineConfig.model_validate(config))
    with pytest.raises(IndexNotReady, match="9 of your documents"):
        pipeline.answer(alice, "Leave?")
    assert company.ingestor.build(pipeline.index) == 11
    assert pipeline.answer(alice, "Leave?").sources


def test_uploading_the_same_file_twice(services, alice, bruno):
    index = services.pipeline().index
    first = services.ingestor.ingest(alice, "a.txt", b"same text", index)
    again = services.ingestor.ingest(alice, "a.txt", b"same text", index)
    assert (first.created, again.created) == (True, False)
    assert again.document == first.document
    # A colleague uploading the same file must not learn that Alice already had it.
    theirs = services.ingestor.ingest(bruno, "a.txt", b"same text", index)
    assert theirs.created and theirs.document.id != first.document.id


def test_an_upload_for_an_experiment_does_not_stop_the_default_pipeline(services, alice, bruno, tmp_path):
    """A search refuses to work while a document is missing from its index, so the default one gets every upload."""
    config = tmp_path / "config"
    shutil.copytree(services.settings.config_dir, config)
    text = (config / "pipelines" / "baseline.yaml").read_text()
    (config / "pipelines" / "experiment.yaml").write_text(re.sub(r"max_chars: \d+", "max_chars: 300", text, count=1))
    services.files = ConfigFiles(config)
    assert services.index_of("experiment").id != services.index_of().id
    added = services.add_document(alice, "hours.txt", b"The office opens at eight.", "experiment", ("everyone",))
    assert added.created
    for name in ("experiment", None):
        assert services.search(name).retrieve(bruno, "When does the office open?")


def test_answers_that_used_a_deleted_document_are_forgotten(company, alice, bruno):
    """The cache is emptied as well, but a trace would go on quoting the document."""
    pipeline = company.pipeline()
    used = pipeline.answer(alice, "How many days of annual leave do full-time employees receive?")
    other = Trace()
    company.traces.save(
        other, alice, pipeline="p", config_id="c", index_id="i", question="q", answer="kept", status="ok"
    )
    handbook = next(each for each in company.documents.readable(bruno) if each.source_name == "employee-handbook.md")
    company.ingestor.delete(bruno, handbook.id)
    assert "deleted" in company.traces.get(alice, used.trace_id).answer
    assert company.traces.get(alice, other.id).answer == "kept"


def test_only_the_owner_can_delete(company, alice, mallory):
    handbook = next(d for d in company.documents.readable(alice) if d.owner_id == "bruno")
    with pytest.raises(InvalidRequest, match="owner"):
        company.ingestor.delete(alice, handbook.id)
    with pytest.raises(NotFound):
        company.ingestor.delete(mallory, handbook.id)


# Identity


def test_config_id_follows_everything_that_can_change_an_answer(services, models, monkeypatch):
    original = services.pipeline().config_id
    assert services.pipeline().config_id == original
    assert services.pipeline("hybrid").config_id != original

    models.digests["mimo-v2.6:9b-q4_K_M"] = "new weights"
    assert services.pipeline().config_id != original
    models.digests.clear()

    prompt = services.files.prompt("rag_answer.v1")
    changed = prompt.model_copy(update={"system": prompt.system + " Be brief."})
    monkeypatch.setattr(services.files, "prompt", lambda name: changed)
    assert services.pipeline().config_id != original


# Traces


def test_a_trace_shows_every_step_but_no_document_text(company, alice, mallory):
    answer = company.pipeline("hybrid_rerank").answer(alice, "What does error E-1042 mean?")
    trace = company.traces.get(alice, answer.trace_id)
    assert [span.name for span in trace.spans] == [
        "retrieve",
        "embed_question",
        "search_dense",
        "search_lexical",
        "rerank",
        "assemble_context",
        "generate",
        "check_answer",
    ]
    assert (trace.status, trace.answer, trace.config_id) == ("ok", answer.text, answer.config_id)
    assert len(trace.spans[0].attributes["hits"]) == len(answer.sources)
    stored = json.dumps(trace.model_dump())
    assert all(hit.chunk.text[:40] not in stored for hit in answer.sources)
    with pytest.raises(NotFound):
        company.traces.get(mallory, answer.trace_id)


def test_half_a_unicode_pair_in_a_question_is_harmless(company, alice):
    """A terminal passes on a stray byte like this. It can be neither embedded nor stored."""
    answer = company.pipeline().answer(alice, "How many days\udce9 of annual leave?")
    assert company.traces.get(alice, answer.trace_id).question == "How many days of annual leave?"


def test_failed_requests_are_recorded(company, chat, alice):
    def fail(_):
        raise InferenceFailed("out of memory")

    chat.reply = fail
    with pytest.raises(InferenceFailed) as caught:
        company.pipeline().answer(alice, "Leave?")
    trace = company.traces.get(alice, caught.value.details["trace_id"])
    assert (trace.status, trace.error_code, trace.answer) == ("error", "inference_failed", None)
    assert trace.spans[-1].name == "generate" and trace.spans[-1].status == "error"


def test_abandoned_requests_are_recorded(company, alice):
    events = company.pipeline().stream(alice, "Leave?")
    trace_id = next(events).trace_id
    next(events)
    events.close()
    trace = company.traces.get(alice, trace_id)
    assert trace.status == "cancelled"
    assert trace.spans[-1].status == "cancelled"


@pytest.mark.parametrize("question", ["", "   ", "x" * 4001])
def test_unusable_questions(company, alice, question):
    with pytest.raises(InvalidRequest):
        company.pipeline().answer(alice, question)
