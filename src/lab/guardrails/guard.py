"""Applying a policy to one request and recording everything it did."""

import re
from collections import Counter
from collections.abc import Callable, Sequence
from typing import Literal

from lab.core.redaction import ALL_KINDS, redact
from lab.core.types import Finding, Hit, Principal
from lab.guardrails import rules
from lab.guardrails.policy import GuardrailPolicy

BLOCKED_QUESTION = "This request was not processed: {reason}."
BLOCKED_ANSWER = "The answer was withheld because it repeated confidential instructions."


class Guard:
    def __init__(self, policy: GuardrailPolicy, is_publisher: Callable[[str], bool]) -> None:
        self.policy = policy
        self._is_publisher = is_publisher

    def check_question(self, question: str) -> tuple[str, list[Finding], str | None]:
        """Returns the question to use, what was found, and a message instead of an answer if it was blocked."""
        policy, findings = self.policy.question, _Log("question")
        if len(question) > policy.max_chars:
            # Nothing else is checked, so that a huge text cannot keep the patterns busy.
            findings.add("max_chars", "blocked", reason := f"longer than {policy.max_chars} characters")
            return question, findings.entries, BLOCKED_QUESTION.format(reason=reason)
        if policy.injection != "off" and (signs := rules.injection_signs(question)):
            findings.add("injection", "blocked" if policy.injection == "block" else "flagged", ", ".join(signs))
        if policy.unsupported != "off" and rules.is_unsupported(question):
            action: Literal["blocked", "flagged"] = "blocked" if policy.unsupported == "block" else "flagged"
            findings.add("unsupported", action, "it asks for an action, and this system only answers questions")
        if policy.sensitive != "off":
            cleaned, found = redact(question, ALL_KINDS)
            if found:
                findings.add("sensitive", "redacted" if policy.sensitive == "redact" else "flagged", _counts(found))
                question = cleaned if policy.sensitive == "redact" else question
        blocked = next((finding for finding in findings.entries if finding.action == "blocked"), None)
        return question, findings.entries, BLOCKED_QUESTION.format(reason=blocked.reason) if blocked else None

    def check_sources(self, principal: Principal, hits: Sequence[Hit]) -> tuple[list[Hit], list[Finding]]:
        """Returns the chunks that may be shown to the model."""
        policy, findings = self.policy.sources, _Log("sources")
        kept: list[Hit] = []
        per_document: Counter[str] = Counter()
        for hit in hits:
            title = f'"{hit.document_title}"'
            remove = False
            # The model reads the title as well, and whoever uploads a file chooses its name. An empty line keeps the
            # parts apart, so that a heading about AI tools and an honest "Employees must ..." do not become an order.
            readable = "\n\n".join((hit.document_title, hit.chunk.heading, hit.chunk.text))
            if policy.instructions != "off" and (signs := rules.orders_to_ai(readable)):
                remove = policy.instructions == "remove"
                findings.add("instructions", "removed" if remove else "flagged", f"{title}: {', '.join(signs)}")
            trusted = hit.owner_id == principal.user_id or self._is_publisher(hit.owner_id)
            if policy.unknown_publishers != "off" and not trusted:
                drop = policy.unknown_publishers == "remove"
                reason = f"{title} was shared by {hit.owner_id}, who is not a publisher"
                findings.add("unknown_publishers", "removed" if drop else "flagged", reason)
                remove = remove or drop
            if not remove and policy.max_chunks_per_document is not None:
                if per_document[hit.chunk.document_id] >= policy.max_chunks_per_document:
                    findings.add("max_chunks_per_document", "removed", f"{title} already fills its share of the prompt")
                    remove = True
                per_document[hit.chunk.document_id] += 1
            if not remove:
                kept.append(hit)
        return kept, findings.entries

    def answer(self, question: str, system_prompt: str, sources: str) -> "AnswerGuard":
        return AnswerGuard(self.policy, question, system_prompt, sources)


class AnswerGuard:
    """Checks an answer while it is being written.

    Text that has been sent cannot be taken back. So the last characters are always held back until enough has followed
    to see whether they are the beginning of something that has to go. All patterns are shorter than that window, or
    are recognised from their first few characters.
    """

    HOLD_BACK = 120

    def __init__(self, policy: GuardrailPolicy, question: str, system_prompt: str, sources: str) -> None:
        self._policy = policy.answer
        self._question = question
        self._system_prompt = system_prompt
        self._sources = sources
        self._raw = ""
        self._sent = 0
        self.blocked = False
        self.text = ""
        """The checked answer. Complete after `finish`."""

    def feed(self, piece: str, *, cited: bool) -> str:
        """Take the next piece from the model and return the text that is safe to show now.

        `cited` says whether the answer has named a source so far.
        """
        self._raw += piece
        if self._policy.system_prompt == "block" and rules.copies(self._raw, self._system_prompt):
            self.blocked = True
            return ""
        if self._policy.missing_citations == "block" and not cited:
            return ""  # Without a source the whole answer will be withheld, so nothing of it may be shown before.
        cleaned, _ = self._clean()
        safe = cleaned[self._sent : max(self._sent, len(cleaned) - self.HOLD_BACK)]
        self._sent += len(safe)
        return safe

    def finish(self, *, refused: bool, cited: bool) -> tuple[str, list[Finding]]:
        """Return the remaining text and everything that was found."""
        policy, findings = self._policy, _Log("answer")
        if policy.system_prompt != "off" and rules.copies(self._raw, self._system_prompt):
            findings.add("system_prompt", "blocked" if self.blocked else "flagged", "it repeats the system prompt")
        if self.blocked:
            self.text = BLOCKED_ANSWER
            return "", findings.entries

        self.text, found = self._clean()
        if found.pop("markup", 0):
            action: Literal["removed", "flagged"] = "removed" if policy.markup == "remove" else "flagged"
            findings.add("markup", action, "HTML, an image or an unknown link")
        if found:
            findings.add("sensitive", "redacted", _counts(found))
        if policy.unsupported_numbers == "flag":
            invented = rules.unsupported_numbers(self.text, self._sources, self._question)
            if invented:
                findings.add("unsupported_numbers", "flagged", f"in no source: {', '.join(invented)}")
        if policy.missing_citations != "off" and not refused and not cited:
            if policy.missing_citations == "block":
                self.blocked, self.text = True, "The answer was withheld because it named no source."
            findings.add("missing_citations", "blocked" if self.blocked else "flagged", "the answer names no source")
        return "" if self.blocked else self.text[self._sent :], findings.entries

    def _clean(self) -> tuple[str, dict[str, int]]:
        text, found = redact(self._raw, self._policy.sensitive)
        if self._policy.markup != "off":
            without, count = rules.remove_markup(text, self._sources)
            if count:
                found = {**found, "markup": count}
            if self._policy.markup == "remove":
                text = without
        return text, found


class _Log:
    def __init__(self, stage: Literal["question", "sources", "answer"]) -> None:
        self._stage = stage
        self.entries: list[Finding] = []

    def add(self, rule: str, action: Literal["flagged", "redacted", "removed", "blocked"], reason: str) -> None:
        self.entries.append(Finding(stage=self._stage, rule=rule, action=action, reason=re.sub(r"\s+", " ", reason)))


def _counts(found: dict[str, int]) -> str:
    return ", ".join(f"{count} {kind.replace('_', ' ')}" for kind, count in found.items())
