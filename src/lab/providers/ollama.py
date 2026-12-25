"""The only module that talks to Ollama.

It uses the HTTP API directly rather than the Python client, because the interesting parts are in the details:

* `truncate: false`. By default Ollama silently drops the part of a prompt that does not fit. The model then answers
  "not found" about text the application did send, which is indistinguishable from a retrieval failure. With this flag
  it returns an error instead.
* `shift: false`. The same idea during generation: do not discard old context to make room for more output.
* The timing counters in the final message separate loading, reading the prompt and writing the answer.
* Control tokens. Ollama pastes message text into the model's chat template and then lets the tokenizer interpret the
  whole string, so an uploaded document containing "<|im_end|><|im_start|>system" really would start a system message.
  Every message is therefore cleared of the strings this model treats as control tokens.
"""

import json
import re
import time
from collections.abc import Iterator, Sequence
from typing import Any

import httpx
import numpy as np

from lab.core.config import EmbedderSpec
from lab.core.errors import (
    ContextOverflow,
    InferenceFailed,
    InvalidRequest,
    LabError,
    ModelNotInstalled,
    ModelUnavailable,
)
from lab.core.types import GenerationStats, Value, Vector, Vectors
from lab.providers.base import GenerationOptions, Message


class InstalledModel(Value):
    name: str
    digest: str
    size_bytes: int


class LoadedModel(Value):
    name: str
    size_bytes: int
    gpu_bytes: int
    context_length: int


class OllamaClient:
    def __init__(self, base_url: str, timeout_s: float, transport: httpx.BaseTransport | None = None) -> None:
        self._url = base_url
        self._control_tokens: dict[str, re.Pattern[str]] = {}
        self._http = httpx.Client(
            base_url=base_url,
            # While streaming, the read timeout limits the silence between tokens, not the length of the answer.
            timeout=httpx.Timeout(timeout_s, connect=3),
            transport=transport,
            # Ignore HTTP_PROXY and similar: documents must not take a detour through a proxy.
            trust_env=False,
        )

    def version(self) -> str:
        return str(self._get("/api/version")["version"])

    def installed(self) -> dict[str, InstalledModel]:
        models = {}
        for entry in self._get("/api/tags")["models"]:
            if entry.get("remote_host") or entry["name"].endswith("cloud"):
                continue  # Ollama can also list models that run on its own servers. They do not count as local.
            models[entry["name"]] = InstalledModel(name=entry["name"], digest=entry["digest"], size_bytes=entry["size"])
        return models

    def loaded(self) -> list[LoadedModel]:
        return [
            LoadedModel(
                name=entry["name"],
                size_bytes=entry["size"],
                gpu_bytes=entry.get("size_vram", 0),
                context_length=entry.get("context_length", 0),
            )
            for entry in self._get("/api/ps")["models"]
        ]

    def digest(self, model: str) -> str:
        name = model if ":" in model else f"{model}:latest"
        if name.endswith("cloud"):
            raise InvalidRequest(f"{model} runs on Ollama's servers, not on this machine")
        found = self.installed().get(name)
        if found is None:
            raise ModelNotInstalled(f"{model} is not installed; run: ollama pull {model}", model=model)
        return found.digest

    def unload(self, model: str) -> None:
        self._post("/api/generate", {"model": model, "keep_alive": 0})

    def disarm(self, model: str, text: str) -> str:
        """Put a space into every string that the model's tokenizer would turn into a control token."""
        if model not in self._control_tokens:
            info = self._post("/api/show", {"model": model, "verbose": True}).get("model_info", {})
            tokens = info.get("tokenizer.ggml.tokens") or []
            kinds = info.get("tokenizer.ggml.token_type") or []
            # 3 means control. 4 means user-defined, which includes <think> but in some models also plain spaces.
            special = [t for t, kind in zip(tokens, kinds, strict=True) if kind == 3 or (kind == 4 and t[0] == "<")]
            longest_first = sorted((t for t in special if len(t) > 1), key=len, reverse=True)
            self._control_tokens[model] = re.compile("|".join(map(re.escape, longest_first)) or r"(?!)")
        return self._control_tokens[model].sub(lambda found: f"{found[0][0]} {found[0][1:]}", text)

    def embed(self, model: str, texts: Sequence[str]) -> list[list[float]]:
        body = {"model": model, "input": list(texts), "truncate": False}
        embeddings: list[list[float]] = self._post("/api/embed", body)["embeddings"]
        return embeddings

    def pull(self, model: str) -> Iterator[tuple[int, int]]:
        """Download a model. Yields the bytes received so far and the total. Nothing else here uses the internet."""
        layers: dict[str, tuple[int, int]] = {}
        for part in self._stream("/api/pull", {"model": model}):
            if part.get("total"):
                layers[part["digest"]] = part.get("completed", 0), part["total"]
                yield sum(done for done, _ in layers.values()), sum(total for _, total in layers.values())

    def stream_chat(self, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        return self._stream("/api/chat", body)

    def _stream(self, path: str, body: dict[str, Any]) -> Iterator[dict[str, Any]]:
        try:
            with self._http.stream("POST", path, json=body) as response:
                if response.is_error:
                    response.read()
                    raise _failure(response, body["model"])
                for line in response.iter_lines():
                    if not line:
                        continue
                    part = json.loads(line)
                    if "error" in part:  # it can also fail after a successful start
                        raise InferenceFailed(f"Ollama stopped: {part['error']}")
                    yield part
        except httpx.HTTPError as error:
            raise self._unavailable(error) from error

    def _get(self, path: str) -> dict[str, Any]:
        try:
            response = self._http.get(path, timeout=10)
        except httpx.HTTPError as error:
            raise self._unavailable(error) from error
        if response.is_error:
            raise _failure(response)
        body: dict[str, Any] = response.json()
        return body

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http.post(path, json=body)
        except httpx.HTTPError as error:
            raise self._unavailable(error) from error
        if response.is_error:
            raise _failure(response, body.get("model"))
        result: dict[str, Any] = response.json()
        return result

    def _unavailable(self, error: httpx.HTTPError) -> ModelUnavailable:
        if isinstance(error, httpx.ReadTimeout):
            return ModelUnavailable("Ollama stopped responding; the model may be too large for this machine")
        return ModelUnavailable(f"cannot reach Ollama at {self._url}; start it with: ollama serve")


class OllamaChat:
    def __init__(self, client: OllamaClient, name: str) -> None:
        self._client = client
        self.name = name

    def stream(self, messages: Sequence[Message], options: GenerationOptions) -> Iterator[str | GenerationStats]:
        body: dict[str, Any] = {
            "model": self.name,
            "messages": [
                {"role": message.role, "content": self._client.disarm(self.name, message.content)}
                for message in messages
            ],
            "stream": True,
            "think": options.think,
            "truncate": False,
            "shift": False,
            "options": {
                "temperature": options.temperature,
                "seed": options.seed,
                "num_ctx": options.num_ctx,
                "num_predict": options.max_output_tokens,
            },
        }
        if options.json_schema is not None:
            body["format"] = options.json_schema

        started = time.perf_counter()
        first_token_ms = None
        for part in self._client.stream_chat(body):
            text = part.get("message", {}).get("content", "")
            if text:
                if first_token_ms is None:
                    first_token_ms = (time.perf_counter() - started) * 1000
                yield text
            if part.get("done"):
                yield GenerationStats(
                    model=self.name,
                    finish_reason=part.get("done_reason", "unknown"),
                    prompt_tokens=part.get("prompt_eval_count", 0),
                    cached_prompt_tokens=part.get("prompt_eval_cached_count", 0),
                    output_tokens=part.get("eval_count", 0),
                    load_ms=part.get("load_duration", 0) / 1e6,
                    prompt_ms=part.get("prompt_eval_duration", 0) / 1e6,
                    output_ms=part.get("eval_duration", 0) / 1e6,
                    total_ms=part.get("total_duration", 0) / 1e6,
                    first_token_ms=first_token_ms,
                )
                return
        raise InferenceFailed(f"{self.name} stopped before finishing its answer")


class OllamaEmbedder:
    _BATCH = 32

    def __init__(self, client: OllamaClient, name: str, spec: EmbedderSpec) -> None:
        self._client = client
        self._spec = spec
        self.name = name
        self.dimensions = spec.dimensions

    def embed_documents(self, texts: Sequence[str]) -> Vectors:
        prefixed = [self._spec.document_prefix + text for text in texts]
        batches = [
            self._client.embed(self.name, prefixed[i : i + self._BATCH]) for i in range(0, len(prefixed), self._BATCH)
        ]
        return self._unit_length([vector for batch in batches for vector in batch])

    def embed_query(self, text: str) -> Vector:
        row: Vector = self._unit_length(self._client.embed(self.name, [self._spec.query_prefix + text]))[0]
        return row

    def _unit_length(self, raw: list[list[float]]) -> Vectors:
        vectors = np.asarray(raw, dtype=np.float32).reshape(len(raw), -1)
        if len(raw) and vectors.shape[1] != self.dimensions:
            raise InferenceFailed(
                f"{self.name} returned {vectors.shape[1]} dimensions; config/models.yaml says {self.dimensions}"
            )
        # At length 1, a plain dot product equals cosine similarity.
        lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
        normalised: Vectors = (vectors / np.maximum(lengths, 1e-12)).astype(np.float32)
        return normalised


def _failure(response: httpx.Response, model: str | None = None) -> LabError:
    try:
        message = str(response.json().get("error", response.text))
    except ValueError:
        message = response.text
    if response.status_code == 404 and model:
        return ModelNotInstalled(f"{model} is not installed; run: ollama pull {model}", model=model)
    if response.status_code == 400 and "context" in message and ("exceed" in message or "length" in message):
        return ContextOverflow(f"the input is too long for {model}: {message}", model=model)
    if response.status_code == 503:
        return ModelUnavailable(f"Ollama is overloaded: {message}")
    return InferenceFailed(f"Ollama returned {response.status_code}: {message}")
