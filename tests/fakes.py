"""Deterministic stand-ins for models, and a tiny PDF writer."""

import re
import zlib
from collections.abc import Callable, Iterator, Sequence

import numpy as np

from lab.core.errors import ModelNotInstalled
from lab.core.types import GenerationStats, Vector, Vectors
from lab.providers.base import Footprint, GenerationOptions, Message


class FakeEmbedder:
    """Counts words into hashed buckets, so texts that share words are similar. Enough to test search logic."""

    name = "fake-embedder"
    dimensions = 768

    def embed_documents(self, texts: Sequence[str]) -> Vectors:
        rows = np.zeros((len(texts), self.dimensions), dtype=np.float32)
        for row, text in zip(rows, texts, strict=True):
            for word in re.findall(r"\w+", text.lower()):
                row[zlib.crc32(word.encode()) % self.dimensions] += 1
        return rows / np.maximum(np.linalg.norm(rows, axis=1, keepdims=True), 1e-12)

    def embed_query(self, text: str) -> Vector:
        return self.embed_documents([text])[0]


class FakeChat:
    """Replies with whatever `reply` returns, one word at a time, and remembers what it was asked."""

    def __init__(self, name: str = "fake-chat") -> None:
        self.name = name
        self.reply: Callable[[Sequence[Message]], str] = lambda _: "It is in the first source [1]."
        self.finish_reason = "stop"
        self.calls: list[tuple[Sequence[Message], GenerationOptions]] = []

    def stream(self, messages: Sequence[Message], options: GenerationOptions) -> Iterator[str | GenerationStats]:
        self.calls.append((messages, options))
        text = self.reply(messages)
        yield from re.findall(r"\S+\s*", text)
        yield GenerationStats(
            model=self.name,
            finish_reason=self.finish_reason,
            prompt_tokens=sum(len(message.content) for message in messages) // 4,
            output_tokens=len(text.split()),
            output_ms=10,
            first_token_ms=1,
        )


class FakeReranker:
    """Counts the words a passage shares with the question."""

    name = "fake-reranker"

    def score(self, question: str, passages: Sequence[str]) -> list[float]:
        words = set(re.findall(r"\w+", question.lower()))
        return [float(len(words & set(re.findall(r"\w+", passage.lower())))) for passage in passages]


class FakeModels:
    def __init__(self) -> None:
        self.the_chat = FakeChat()
        self.chats: dict[str, FakeChat] = {}
        """Models that should behave differently from `the_chat`."""
        self.digests: dict[str, str] = {}
        self.missing: set[str] = set()
        self.released: list[str] = []

    def chat(self, name: str) -> FakeChat:
        return self.chats.get(name, self.the_chat)

    def embedder(self, name: str) -> FakeEmbedder:
        return FakeEmbedder()

    def reranker(self, name: str) -> FakeReranker:
        return FakeReranker()

    def digest(self, name: str) -> str:
        if name in self.missing:
            raise ModelNotInstalled(f"{name} is not installed; run: ollama pull {name}")
        return self.digests.get(name, f"digest-of-{name}")

    def footprint(self, name: str) -> Footprint:
        return Footprint(memory_bytes=2**30, gpu_share=1, context_length=8192)

    def release(self, name: str) -> None:
        self.released.append(name)


def make_pdf(*pages: str) -> bytes:
    """The smallest useful PDF: one block of Helvetica per page. An empty string gives a page without text."""
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    kids = []
    for page in pages:
        lines = "".join("({}) Tj T* ".format(re.sub(r"([()\\])", r"\\\1", line)) for line in page.split("\n") if line)
        stream = f"BT /F1 12 Tf 14 TL 72 720 Td {lines}ET".encode("latin-1")
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
            b"/Resources << /Font << /F1 3 0 R >> >> >>" % len(objects)
        )
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>".encode()

    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    size = len(objects) + 1
    return (
        out
        + b"xref\n0 %d\n0000000000 65535 f \n" % size
        + table
        + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (size, len(out))
    )
