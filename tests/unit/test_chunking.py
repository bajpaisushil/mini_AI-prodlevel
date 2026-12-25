"""The guarantees listed in lab.retrieval.chunking, checked against generated input."""

import time
from itertools import pairwise

from hypothesis import given, settings
from hypothesis import strategies as st

from lab.core.config import ChunkingConfig
from lab.retrieval.chunking import split

# Ordinary words mixed with everything that has special meaning to the splitter.
_piece = st.one_of(
    st.text(alphabet="abcdef", min_size=1, max_size=12),
    st.sampled_from(
        [" ", "  ", "\n", "\n\n", ". ", "! ", "# Title\n", "## Part\n", "```\n", "| a | b |\n", "é", "नमस्ते"]
    ),
    st.text(alphabet="xyz", min_size=300, max_size=900),
)
documents = st.lists(_piece, max_size=60).map("".join)
configs = st.builds(
    lambda size, share: ChunkingConfig(max_chars=size, overlap_chars=int(size * share)),
    st.integers(200, 600),
    st.floats(0, 0.5),
)


@settings(max_examples=300, deadline=None)
@given(documents, configs, st.sampled_from(["markdown", "text"]))
def test_guarantees_hold_for_any_document(text, config, media_type):
    passages = split(text, config, media_type)

    covered = bytearray(len(text))
    for passage in passages:
        assert 0 < passage.end - passage.start <= config.max_chars
        assert not text[passage.start].isspace() and not text[passage.end - 1].isspace()
        covered[passage.start : passage.end] = b"\x01" * (passage.end - passage.start)
    assert all(covered[i] or character.isspace() for i, character in enumerate(text)), "some text is in no passage"

    for before, after in pairwise(passages):
        assert before.start < after.start and before.end < after.end, "one passage contains another"
        assert before.end - after.start <= config.overlap_chars


def test_a_passage_never_crosses_a_heading():
    text = "# Policy\n\nIntro.\n\n## Refunds\n\nWithin 30 days.\n\n## Returns\n\nIn the box."
    passages = split(text, ChunkingConfig(), "markdown")
    assert [p.heading for p in passages] == ["Policy", "Policy > Refunds", "Policy > Returns"]
    assert "Returns" not in text[passages[1].start : passages[1].end]


def test_a_heading_without_a_body_stays_with_the_next_section():
    text = "# Handbook\n\n## Leave\n\n### Annual leave\n\n26 days."
    (only,) = split(text, ChunkingConfig(), "markdown")
    assert only.heading == "Handbook > Leave > Annual leave"


def test_headings_lose_their_closing_marks_and_have_a_limit():
    """They are repeated in front of every passage, so a huge one would multiply the text."""
    text = f"## Refunds ##  \n\nWithin 30 days.\n\n## {'h' * 5000}\n\nIn the box."
    short, long = split(text, ChunkingConfig(), "markdown")[0], split(text, ChunkingConfig(), "markdown")[-1]
    assert short.heading == "Refunds" and len(long.heading) == 200


def test_a_comment_inside_a_code_block_is_not_a_heading():
    text = "# Setup\n\nRun this:\n\n```\n# install\nmake\n```\n\nDone."
    assert [p.heading for p in split(text, ChunkingConfig(), "markdown")] == ["Setup"]


def test_hostile_text_does_not_keep_the_patterns_busy():
    """Each of these once took time that grows with the square or the cube of the length."""
    start = time.perf_counter()
    for text in ("`" * 100_000 + "a`", "# x" + " " * 20_000 + "y", "#" * 100_000):
        split(text, ChunkingConfig(), "text/markdown")
    assert time.perf_counter() - start < 1


def test_a_fact_on_a_boundary_is_whole_in_one_passage():
    sentences = [f"Sentence number {i} is here." for i in range(40)]
    text = " ".join(sentences)
    passages = split(text, ChunkingConfig(max_chars=200, overlap_chars=60), "text")
    assert all(any(s in text[p.start : p.end] for p in passages) for s in sentences)


def test_a_passage_of_a_pdf_lies_on_one_page():
    """Otherwise a citation would name the page where the passage begins and not the one with the fact."""
    pages = ["First page.", "", "Third page, with a longer text. " * 12, "Last page."]
    text, starts = "", []
    for page in pages:
        text += "\n\n" if text and page else ""
        starts.append(len(text))
        text += page
    passages = split(text, ChunkingConfig(max_chars=200, overlap_chars=60), "pdf", starts)
    assert {passage.page for passage in passages} == {1, 3, 4}
    assert all(text[passage.start : passage.end] in pages[passage.page - 1] for passage in passages)


def test_a_code_block_on_one_line_does_not_hide_later_headings():
    text = "# Setup\n\n```make install```\n\n# Usage\n\nRun it."
    assert [p.heading for p in split(text, ChunkingConfig(), "markdown")] == ["Setup", "Usage"]
