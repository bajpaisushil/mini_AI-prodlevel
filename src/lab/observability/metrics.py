"""Totals over many requests, computed from traces.

Traces already contain every number a dashboard needs, so there is no second set of counters that could disagree with
them. Adding up a few thousand rows takes milliseconds; a larger system would aggregate them as they arrive.
"""

import json
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from lab.core.types import Value


class ModelUsage(Value):
    requests: int
    failures: int
    prompt_tokens: int
    reused_tokens: int
    output_tokens: int
    first_token_p50_ms: float
    first_token_p95_ms: float
    output_tokens_per_s: float


class Bucket(Value):
    start: str
    requests: int
    errors: int
    p50_ms: float
    p95_ms: float


class Metrics(Value):
    requests: int
    outcomes: dict[str, int]
    """answered, refused, blocked, error or cancelled"""
    errors: dict[str, int]
    pipelines: dict[str, int]
    p50_ms: float
    p95_ms: float
    """Of 20 requests, 19 were faster than this. An average would hide the slow ones."""
    cache_lookups: int
    cache_hits: int
    models: dict[str, ModelUsage]
    guardrails: dict[str, int]
    """How often each rule reacted, by "rule action"."""
    timeline: tuple[Bucket, ...]


def summarise(requests: Sequence[Mapping[str, Any]], spans: Sequence[Mapping[str, Any]], bucket: timedelta) -> Metrics:
    outcomes = Counter(row["outcome"] or row["status"] for row in requests)
    durations = [row["duration_ms"] for row in requests]
    generations: dict[str, list[dict[str, Any]]] = defaultdict(list)
    failures: Counter[str] = Counter()
    guardrails: Counter[str] = Counter()
    lookups = hits = 0
    for span in spans:
        facts = json.loads(span["attributes"])
        if span["name"] == "generate":
            if span["status"] == "error":
                failures[facts["model"]] += 1
            elif "output_tokens" in facts:
                generations[facts["model"]].append(facts)
        elif span["name"] == "look_in_cache":
            lookups += 1
            hits += bool(facts.get("found"))
        else:
            guardrails.update(facts.get("findings", ()))
    return Metrics(
        requests=len(requests),
        outcomes=dict(outcomes),
        errors=dict(Counter(row["error_code"] for row in requests if row["error_code"])),
        pipelines=dict(Counter(row["pipeline"] for row in requests)),
        p50_ms=_percentile(durations, 50),
        p95_ms=_percentile(durations, 95),
        cache_lookups=lookups,
        cache_hits=hits,
        models={
            name: _usage(generations[name], failures[name]) for name in sorted(generations.keys() | failures.keys())
        },
        guardrails=dict(guardrails.most_common()),
        timeline=tuple(_timeline(requests, bucket)),
    )


def _usage(generations: Sequence[dict[str, Any]], failures: int) -> ModelUsage:
    first = [each["first_token_ms"] for each in generations if each.get("first_token_ms") is not None]
    writing_ms = sum(each["output_ms"] for each in generations)
    output = sum(each["output_tokens"] for each in generations)
    return ModelUsage(
        requests=len(generations),
        failures=failures,
        prompt_tokens=sum(each["prompt_tokens"] for each in generations),
        reused_tokens=sum(each["cached_prompt_tokens"] for each in generations),
        output_tokens=output,
        first_token_p50_ms=_percentile(first, 50),
        first_token_p95_ms=_percentile(first, 95),
        output_tokens_per_s=output / writing_ms * 1000 if writing_ms else 0.0,
    )


def _timeline(requests: Sequence[Mapping[str, Any]], bucket: timedelta) -> list[Bucket]:
    grouped: dict[datetime, list[Mapping[str, Any]]] = defaultdict(list)
    for row in requests:
        time = datetime.fromisoformat(row["created_at"])
        midnight = time.replace(hour=0, minute=0, second=0, microsecond=0)
        grouped[midnight + (time - midnight) // bucket * bucket].append(row)
    return [
        Bucket(
            start=start.isoformat(),
            requests=len(rows),
            errors=sum(row["status"] == "error" for row in rows),
            p50_ms=_percentile([row["duration_ms"] for row in rows], 50),
            p95_ms=_percentile([row["duration_ms"] for row in rows], 95),
        )
        for start, rows in sorted(grouped.items())
    ]


def _percentile(values: Sequence[float], q: float) -> float:
    return float(np.percentile(values, q)) if values else 0.0
