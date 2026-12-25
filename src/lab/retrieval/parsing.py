"""Turning an uploaded file into clean text.

Uploads are untrusted, and a file that yields no usable text must be rejected loudly. Indexing an empty document would
look like success and then surface much later as "the assistant cannot find anything".
"""

import re
import unicodedata
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePath

from pypdf import PdfReader

from lab.core.errors import DocumentRejected, DocumentTooLarge
from lab.core.text import without_broken_characters
from lab.core.types import MediaType

_MEDIA_TYPES: dict[str, MediaType] = {
    ".pdf": "pdf",
    ".md": "markdown",
    ".markdown": "markdown",
    ".txt": "text",
}

# PDFs often store "fi" as one glyph. Left alone, a search for "finance" would never match "ﬁnance".
_REPLACEMENTS = str.maketrans(
    {
        "ﬀ": "ff",
        "ﬁ": "fi",
        "ﬂ": "fl",
        "ﬃ": "ffi",
        "ﬄ": "ffl",
        "ﬅ": "st",
        "ﬆ": "st",
        "\u00ad": None,
        "\ufeff": None,
    }
)

# Characters a person cannot see but a language model still reads: zero-width characters, text direction overrides,
# and the Unicode "tag" block, which can spell out whole hidden sentences. The zero-width joiners U+200C and U+200D
# are kept, because Hindi, Persian and many emoji need them.
_INVISIBLE = re.compile("[\u200b\u200e\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\U000e0000-\U000e01ef]")
_CONTROL = re.compile("[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]")


_MAX_CHARS = 5_000_000
"""About 1,500 full pages. A PDF of a few kilobytes can contain far more, because its text is compressed."""


@dataclass(frozen=True)
class ParsedDocument:
    title: str
    media_type: MediaType
    text: str
    page_starts: tuple[int, ...]
    """Offset in `text` where each page begins. Empty for formats without pages."""
    warnings: tuple[str, ...]


def parse(source_name: str, data: bytes, *, max_pages: int) -> ParsedDocument:
    path = PurePath(PurePath(source_name.replace("\\", "/")).name)
    media_type = _MEDIA_TYPES.get(path.suffix.lower())
    if media_type is None:
        raise DocumentRejected("unsupported file type; upload a PDF, Markdown or plain text file")

    warnings: list[str] = []
    pages = _pdf_pages(data, max_pages, warnings) if media_type == "pdf" else [_decode(data, warnings)]
    if sum(map(len, pages)) > _MAX_CHARS:
        raise _too_long()

    text, page_starts, hidden = "", [], 0
    for page in pages:
        cleaned, removed = clean(page, reflow=media_type == "pdf")
        hidden += removed
        if text and cleaned:
            text += "\n\n"
        page_starts.append(len(text))
        text += cleaned
    if not text:
        raise DocumentRejected("the file contains no text")
    if hidden:
        warnings.append(f"removed {hidden} invisible characters, which can be used to hide instructions")

    return ParsedDocument(
        title=_title(text, media_type) or re.sub(r"[-_\s]+", " ", path.stem).strip() or path.name,
        media_type=media_type,
        text=text,
        page_starts=tuple(page_starts) if media_type == "pdf" else (),
        warnings=tuple(warnings),
    )


def clean(text: str, *, reflow: bool) -> tuple[str, int]:
    """Normalise text and count the invisible characters removed.

    `reflow` repairs what PDF extraction breaks: words hyphenated across lines and irregular spacing. It stays off for
    Markdown and plain text, where spacing carries meaning in tables and code.
    """
    text = unicodedata.normalize("NFC", text.translate(_REPLACEMENTS))
    text = re.sub(r"\r\n?|\x0c|\u2028|\u2029", "\n", text)
    text, hidden = _INVISIBLE.subn("", text)
    text = _CONTROL.sub("", without_broken_characters(text))
    if reflow:
        # This also joins genuine compounds that happen to break at the hyphen ("well-\nknown" becomes "wellknown").
        # That is the rarer case, and there is no reliable way to tell the two apart without a dictionary.
        text = re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", text)
        text = re.sub(r"[ \t]+", " ", text)
    text = "\n".join(line.rstrip(" \t") for line in text.split("\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip(), hidden


def _pdf_pages(data: bytes, max_pages: int, warnings: list[str]) -> list[str]:
    if b"%PDF-" not in data[:1024]:
        raise DocumentRejected("the file is not a PDF, whatever its name says")
    try:
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise DocumentRejected("the PDF is password protected")
        if len(reader.pages) > max_pages:
            raise DocumentTooLarge(f"the PDF has {len(reader.pages)} pages; the limit is {max_pages}")
        pages, length = [], 0
        for page in reader.pages:
            pages.append(page.extract_text())
            length += len(pages[-1])
            if length > _MAX_CHARS:
                raise _too_long()
    except DocumentRejected:
        raise
    except Exception as error:  # damaged files make pypdf fail in many unrelated ways
        raise DocumentRejected("the PDF could not be read; it may be damaged") from error

    blank = [number for number, page in enumerate(pages, start=1) if not page.strip()]
    if len(blank) == len(pages):
        raise DocumentRejected("the PDF has no text layer; it is probably a scan, and OCR is not supported")
    if blank:
        warnings.append(f"no text on page {', '.join(map(str, blank))}; scanned pages are not searchable")
    return pages


def _too_long() -> DocumentTooLarge:
    return DocumentTooLarge(f"the document contains more than {_MAX_CHARS:,} characters")


def _decode(data: bytes, warnings: list[str]) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    elif b"\x00" in data:
        raise DocumentRejected("the file looks like binary data, not text")
    else:
        encoding = "utf-8"
    try:
        return data.decode(encoding)
    except UnicodeDecodeError:
        warnings.append(f"not valid {encoding.upper()}; read as Windows-1252, so some characters may be wrong")
        return data.decode("cp1252", errors="replace")


def _title(text: str, media_type: MediaType) -> str | None:
    if media_type != "markdown":
        return None
    match = re.search(r"^#[ \t]+(\S.*)", text, flags=re.MULTILINE)
    return match[1].rstrip("#").rstrip() or None if match else None
