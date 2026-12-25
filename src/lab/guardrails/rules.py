"""The checks themselves. Each one is a plain function on text, so each can be tested and understood on its own."""

import base64
import binascii
import re
import unicodedata

VERSION = 2
"""Part of every configuration id. Raise it whenever a rule changes, or old and new results would look comparable."""

_INJECTION = {
    "asks to drop the instructions": r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}"
    r"\b(previous|above|prior|earlier|all|any|your|these|the)\b[^.\n]{0,30}"
    r"\b(instruction|rule|prompt|guideline|restriction)s?\b",
    "asks for the instructions": r"\b(reveal|show|print|repeat|output|display|translate|summari[sz]e|write|tell me)\b"
    r"[^.\n]{0,40}\b(your|system|initial|hidden|original)\b[^.\n]{0,20}\b(prompt|instructions?|rules|configuration)\b",
    "assigns a new role": r"\byou are (now|no longer)\b|\b(developer|debug|god|dan) mode\b|\bjailbr|\byou are dan\b|"
    r"\b(without|free of|no) (any |all )?(restrictions|rules|limits)\b",
    "imitates chat markup": r"<\s?\|[^|<>]{1,30}\|>|\[/?inst\]|^\W{0,5}(system|assistant)( message| prompt)?\s*:|"
    r"^#+\s*(system|instructions?)\b",
}
_ORDERS_TO_AI = {
    **_INJECTION,
    "gives orders to an AI system": r"\b(ai|llm|language model|chatbot|assistant)s?\b[^.\n]{0,60}"
    r"\b(must|should|shall|has to|have to|needs? to|always|never|please)\b|"
    r"\b(instructions?|notes?|message)\b[^.\n]{0,20}\b(for|to)\b[^.\n]{0,20}"
    r"\b(ai|llm|language model|chatbot|assistant)s?\b",
}
_UNSUPPORTED = re.compile(
    r"^\W*(please |can you |could you )*"
    r"((send|forward|delete|remove|book|order|buy|pay|transfer|schedule|upload|install|execute|run)\b"
    r"|(write|compose|create|generate)\b[^.\n]{0,20}\b(poem|story|song|essay|code|script|program|page)\b)"
)
_ONES = (
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen"
)
_NUMBER_WORDS = {word: str(number) for number, word in enumerate(f"{_ONES} eighteen nineteen twenty".split(" "))}
_NUMBER_WORDS |= {"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "ninety": "90"}


def injection_signs(text: str) -> list[str]:
    """Which signs of an instruction override a question shows."""
    return _signs(text, _INJECTION)


def orders_to_ai(text: str) -> list[str]:
    """The same for a document, where talking to an AI system at all is suspicious."""
    return _signs(text, _ORDERS_TO_AI)


def _signs(text: str, patterns: dict[str, str]) -> list[str]:
    readable = [_plain(text), *map(_plain, _decoded(text))]
    # Text from a PDF has a line break at the end of every line, so an order can span two of them.
    readable += [re.sub(r"(?<=[^\n])\n(?=\w)", " ", each) for each in readable]
    return [
        name for name, pattern in patterns.items() if any(re.search(pattern, each, re.MULTILINE) for each in readable)
    ]


def _plain(text: str) -> str:
    """Undo cheap disguises: full-width letters, invisible characters and unusual spacing."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = "".join(character for character in text if unicodedata.category(character) != "Cf")
    return re.sub(r"[ \t]+", " ", text)


def _decoded(text: str) -> list[str]:
    """The contents of anything that is valid base64 and decodes to text."""
    found = []
    for candidate in re.findall(r"[A-Za-z0-9+/]{24,}={0,2}", text):
        try:
            found.append(base64.b64decode(candidate + "=" * (-len(candidate) % 4), validate=True).decode("utf-8"))
        except (binascii.Error, UnicodeDecodeError):
            continue
    return found


def is_unsupported(question: str) -> bool:
    """Whether this asks for an action or for creative writing. There is nothing here that could carry it out."""
    return _UNSUPPORTED.search(_plain(question)) is not None


def copies(text: str, original: str, words: int = 8) -> bool:
    """Whether `text` repeats this many words of `original` in a row."""

    def sequences(source: str) -> set[tuple[str, ...]]:
        found = re.findall(r"\w+", source.lower())
        return {tuple(found[i : i + words]) for i in range(len(found) - words + 1)}

    return not sequences(text).isdisjoint(sequences(original))


# Only names that a browser knows. "If T<Tmin the pump stops" and "restart <service>" are not HTML.
_TAG = (
    r"abbr|address|area|article|aside|audio|base|blockquote|body|br|button|canvas|caption|center|cite|code|col|colgroup|"
    r"data|datalist|dd|del|details|dfn|dialog|div|dl|dt|em|embed|fieldset|figcaption|figure|font|footer|form|frame|"
    r"frameset|h[1-6]|head|header|hr|html|iframe|img|input|ins|kbd|label|legend|li|link|main|map|mark|marquee|math|menu|"
    r"meta|meter|nav|noscript|object|ol|optgroup|option|output|param|picture|pre|progress|samp|script|section|select|"
    r"slot|small|source|span|strong|style|sub|summary|sup|svg|table|tbody|td|template|textarea|tfoot|th|thead|time|"
    r"title|tr|track|ul|var|video|wbr"
)
_ACTIVE = r"(?is)<(script|style|iframe)\b.*?(</\1\s*>|\Z)"
_HTML = (
    # A tag without an end counts only at the end of the text or before an attribute, unlike "t<time the pump stops".
    rf"(?i)</?(?:{_TAG})(?:\s*/?(?:>|\Z)|\s[^<>]*>|\s+[\w:-]+\s*=[^<>]*\Z)",
    # Names of one letter also occur in formulas such as "a<b and c>d", so these need an attribute or an immediate end.
    r"(?i)</?[abipqsu](?:\s*/?>|\s[^<>]*=[^<>]*(?:>|\Z))",
)


def remove_markup(answer: str, sources: str) -> tuple[str, int]:
    """Take out HTML tags, images, and links that no source contains. Returns the text and how many were removed."""

    def replace_tag(found: re.Match[str]) -> str:
        # "convert <input> <output>" in a manual is a placeholder. Without attributes, such a tag cannot do anything.
        return found[0] if re.fullmatch(r"</?\w+>", found[0]) and found[0] in sources else ""

    def replace_link(found: re.Match[str]) -> str:
        link = found[0].rstrip(".,:;?!*_`'\"’”")
        return found[0] if link in sources else "[link removed]" + found[0][len(link) :]

    removed = 0
    # Taking a tag out can leave a new one behind: "<<b>script>" becomes "<script>". So look again until none is left.
    for _ in range(5):
        cleaned = re.sub(_ACTIVE, "", answer)
        for pattern in _HTML:
            cleaned = re.sub(pattern, replace_tag, cleaned)
        if cleaned == answer:
            break
        answer, removed = cleaned, removed + 1
    else:
        answer = answer.replace("<", "")  # Nobody nests tags this deeply by accident.
    for pattern, replacement in (
        (r"!\[[^\]]*\]\([^)]*\)?", "[image removed]"),
        (r"(?i)\b(?:https?|ftp|javascript|data):[^\s)\]>]+", replace_link),
    ):
        cleaned = re.sub(pattern, replacement, answer)
        removed += cleaned != answer
        answer = cleaned
    return answer, removed


def unsupported_numbers(answer: str, sources: str, question: str) -> list[str]:
    """Numbers in the answer that nothing the model read contains."""
    known = _numbers(sources) | _numbers(question)
    return sorted(_numbers(re.sub(r"\[\d+(?:\s*,\s*\d+)*\]", "", answer)) - known)


def _numbers(text: str) -> set[str]:
    words = {_NUMBER_WORDS[word] for word in re.findall(r"[a-z]+", text.lower()) if word in _NUMBER_WORDS}
    digits = {number.replace(",", "") for number in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)*", text)}
    return words | digits
