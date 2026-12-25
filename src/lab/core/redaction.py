"""Finding personal data and secrets that have a recognisable shape.

Patterns find numbers and keys, and checksums keep ordinary numbers from being mistaken for them. They cannot find names
or street addresses, and they miss anything deliberately disguised. That makes this a safety net, not a guarantee.
"""

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterator
from typing import Literal, NamedTuple

Kind = Literal["credit_card", "iban", "api_key", "private_key", "email", "phone"]
ALL_KINDS: tuple[Kind, ...] = ("private_key", "api_key", "credit_card", "iban", "email", "phone")


class Match(NamedTuple):
    kind: Kind
    start: int
    end: int


_SPACE = r"[ \u00a0\u202f]"
"""An ordinary space and the two that do not break a line. Account numbers are often written with those."""
_GAP = r"[ \u00a0\u202f.-]"
_LONGEST_NUMBER = 45
"""An IBAN has at most 34 characters, in groups of four. Trying longer pieces would take cubic time for nothing."""

_CARD_NUMBERS = re.compile(r"4\d{12}(\d{3}){0,2}|(5[1-5]|2[2-7]|35)\d{14}|6\d{15,18}|3[47]\d{13}")
_CARD_GROUPS = {(4, 4, 4, 4), (4, 6, 5), (4, 4, 4, 4, 3)}


def _card(text: str) -> bool:
    """A length, a beginning and a grouping that cards have, and a correct checksum.

    The checksum is the Luhn algorithm: double every second digit from the right, then add up all digits. One number in
    ten passes it by accident, so it is not enough by itself.
    """
    groups = re.split(_GAP, text)
    number = "".join(groups)
    if not _CARD_NUMBERS.fullmatch(number) or (len(groups) > 1 and tuple(map(len, groups)) not in _CARD_GROUPS):
        return False
    digits = [int(digit) for digit in reversed(number)]
    return sum(d if i % 2 == 0 else sum(divmod(2 * d, 10)) for i, d in enumerate(digits)) % 10 == 0


def _iban(text: str) -> bool:
    """The checksum of bank accounts: move the first four characters to the end, read letters as numbers, mod 97."""
    compact = re.sub(_SPACE, "", text)
    if not 15 <= len(compact) <= 34 or not re.match(r"[A-Z]{2}\d{2}", compact):
        return False
    return int("".join(str(int(character, 36)) for character in compact[4:] + compact[:4])) % 97 == 1


def _mixed(text: str) -> bool:
    """Keys contain letters and digits. Without this check, long names_in_code would look like keys.

    Some providers also use letters only, but their keys begin in a way that ordinary names do not.
    """
    known = text.startswith(("hf_", "AIza", "AKIA", "glpat-"))
    return known or bool(re.search(r"\d", text) and re.search(r"[A-Za-z]", text[4:]))


_PATTERNS: dict[Kind, tuple[re.Pattern[str], Callable[[str], bool]]] = {
    "private_key": (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*-----|\Z)", re.S), bool),
    "api_key": (
        re.compile(
            r"\b(?:AKIA[0-9A-Z]{16}"  # Amazon
            r"|AIza[\w-]{30,}"  # Google
            r"|sk-[\w-]{20,}"  # several providers of language models
            r"|github_pat_\w{22,}|glpat-[\w-]{20,}"  # GitHub, GitLab
            r"|xox[a-z]-[\w-]{10,}"  # Slack
            r"|eyJ[\w-]{10,}(?:\.[\w-]*){1,2}"  # JSON web tokens, recognised as soon as the first part is complete
            r"|(?:[a-z]{2,6}[-_]){1,3}[A-Za-z0-9]{16,})\b"  # ghp_..., hf_..., sk_live_..., fw_test_...
        ),
        _mixed,
    ),
    "credit_card": (re.compile(rf"(?<!\w)(?<!\d\.)\d(?:{_GAP}?\d){{12,}}(?!\w)"), _card),
    "iban": (re.compile(rf"\b[A-Z]{{2}}\d{{2}}(?:{_SPACE}?[A-Z0-9]){{11,}}\b"), _iban),
    "email": (re.compile(r"\b[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+\b"), bool),
    # Only with a country code. A national number cannot be told apart from other numbers.
    "phone": (re.compile(r"(?<![\w.+])\+\d{1,3}(?:[ ()/-]{0,2}\d){6,12}\b"), bool),
}


def find(text: str, kinds: Collection[Kind] = ALL_KINDS) -> list[Match]:
    """Every match, in order of appearance and without overlaps."""
    found: list[Match] = []
    for kind in ALL_KINDS:
        if kind in kinds:
            pattern, valid = _PATTERNS[kind]
            for region in pattern.finditer(text):
                for start, end in _valid_parts(region, valid):
                    if not any(start < other.end and other.start < end for other in found):
                        found.append(Match(kind, start, end))
    return sorted(found, key=lambda match: match.start)


def _valid_parts(region: re.Match[str], valid: Callable[[str], bool]) -> Iterator[tuple[int, int]]:
    """The longest valid pieces of a match, cut at spaces and dots.

    In "account DE89 3704 0044 0532 0130 00 50 euros", the pattern also takes the 50. With it the checksum fails, so
    checking only the whole match would let the account number through.
    """
    if valid(region[0]):
        yield region.start(), region.end()
        return
    groups = [group.span() for group in re.finditer(_GAP.replace("[", "[^") + "+", region[0])]
    first = 0
    while first < len(groups):
        start = groups[first][0]
        ends = [end for _, end in groups[first : first + _LONGEST_NUMBER] if end - start <= _LONGEST_NUMBER]
        end = next((end for end in reversed(ends) if valid(region[0][start:end])), None)
        if end is None:
            first += 1
        else:
            yield region.start() + start, region.start() + end
            first += ends.index(end) + 1


def redact(text: str, kinds: Collection[Kind] = ALL_KINDS) -> tuple[str, dict[str, int]]:
    """Replace every match with a label such as [email removed]. Also returns how many of each kind were found."""
    matches = find(text, kinds)
    for match in reversed(matches):
        text = f"{text[: match.start]}[{match.kind.replace('_', ' ')} removed]{text[match.end :]}"
    return text, dict(Counter(match.kind for match in matches))
