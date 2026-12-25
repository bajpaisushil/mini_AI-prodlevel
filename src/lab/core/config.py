"""Configuration, split by one question: can this setting change an answer?

* `Settings` cannot. Paths, URLs and limits, read from the environment.
* `PipelineConfig` can. Chunking, models, retrieval and prompts, read from config/pipelines/*.yaml. It is frozen and
  hashed into an id that every trace stores, so two results are comparable exactly when their ids match, and a later
  regression report can name the setting that changed.
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from lab.core.errors import InvalidRequest, UnknownUser
from lab.core.types import Principal

PROJECT_ROOT = Path(__file__).resolve().parents[3]
WEBSITE = PROJECT_ROOT / "web" / "dist"


def fingerprint(payload: object) -> str:
    """A short, stable hash of any JSON-compatible value. Key order does not matter."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()[:12]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LAB_", env_file=PROJECT_ROOT / ".env", extra="ignore")

    data_dir: Path = Path("data")
    config_dir: Path = Path("config")
    default_pipeline: str = "auto"
    """A file in config/pipelines. "auto" chooses by the memory of this computer; see Services.default_pipeline."""
    ollama_url: str = "http://127.0.0.1:11434"
    allow_remote_ollama: bool = False
    ollama_timeout_s: float = Field(default=300, gt=0)
    max_upload_mb: int = Field(default=20, gt=0)
    max_pdf_pages: int = Field(default=500, gt=0)
    log_level: str = "INFO"
    api_docs: bool = False
    """Serve /docs. Off by default, because that page loads its code from a server on the internet."""

    @field_validator("data_dir", "config_dir")
    @classmethod
    def _relative_to_project(cls, path: Path) -> Path:
        return path if path.is_absolute() else PROJECT_ROOT / path

    @model_validator(mode="after")
    def _stay_local(self) -> Self:
        host = urlsplit(self.ollama_url).hostname
        if host not in {"localhost", "127.0.0.1", "::1"} and not self.allow_remote_ollama:
            raise ValueError(
                f"LAB_OLLAMA_URL points at {host!r}, so documents would leave this machine. "
                "Set LAB_ALLOW_REMOTE_OLLAMA=true if that is intended."
            )
        return self


def read_settings() -> Settings:
    """The settings of this computer. A wrong value becomes one readable sentence."""
    try:
        return Settings()
    except ValidationError as error:
        problems = "; ".join(": ".join([*map(str, each["loc"]), each["msg"]]) for each in error.errors())
        raise InvalidRequest(f"wrong setting in .env or in the environment: {problems}") from error


class Frozen(BaseModel):
    """Immutable, and strict about unknown keys: a typo in a YAML file must fail, not be ignored."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class ChunkingConfig(Frozen):
    max_chars: int = Field(default=1000, ge=200, le=8000)
    overlap_chars: int = Field(default=150, ge=0)

    @model_validator(mode="after")
    def _overlap_leaves_room(self) -> Self:
        if self.overlap_chars > self.max_chars // 2:
            raise ValueError("overlap_chars must be at most half of max_chars")
        return self


class IndexConfig(Frozen):
    """Only the choices that change what is stored. Pipelines that agree on these share one index."""

    chunking: ChunkingConfig = ChunkingConfig()
    embedding_model: str


class RetrievalConfig(Frozen):
    mode: Literal["dense", "lexical", "hybrid"] = "dense"
    top_k: int = Field(default=5, ge=1, le=50)
    candidates: int = Field(default=20, ge=1, le=200)
    """How many results each search returns before fusion, reranking and the final cut to top_k."""
    rrf_k: int = Field(default=60, ge=1)
    reranker: str | None = None

    @model_validator(mode="after")
    def _enough_candidates(self) -> Self:
        if self.candidates < self.top_k:
            raise ValueError("candidates must be at least top_k")
        return self


class GenerationConfig(Frozen):
    model: str
    prompt: str
    temperature: float = Field(default=0.0, ge=0, le=2)
    seed: int = 7
    num_ctx: int = Field(default=8192, ge=1024)
    max_output_tokens: int = Field(default=512, ge=16)
    max_context_chars: int = Field(default=9000, ge=500)
    think: bool = False


class CacheConfig(Frozen):
    mode: Literal["exact", "semantic"] = "exact"
    """exact: the same prompt. semantic: the same person, the same sources and a similar question."""
    min_similarity: float = Field(default=0.97, ge=0, le=1)
    """Only for semantic. Similar questions can have different answers, so measure before lowering this."""
    max_age_hours: float = Field(default=24, gt=0)


class PipelineConfig(Frozen):
    name: str
    description: str = ""
    index: IndexConfig
    retrieval: RetrievalConfig = RetrievalConfig()
    generation: GenerationConfig
    guardrails: str | None = None
    """A file in config/guardrails. Without it, only the access rules apply, which are never optional."""
    routing: str | None = None
    """A file in config/routing. Without it, generation.model answers every question."""
    cache: CacheConfig | None = None

    @model_validator(mode="after")
    def _one_chunk_fits(self) -> Self:
        needed = self.index.chunking.max_chars + 400  # 400: headroom for the tags and title around a source
        if self.generation.max_context_chars < needed:
            raise ValueError(f"max_context_chars must be at least {needed}, or no chunk would fit the prompt")
        return self

    def behaviour(self) -> dict[str, object]:
        """Everything that can change an answer.

        Labels are left out, because renaming a pipeline must not make its results look incomparable. So are features
        that are switched off, which means that adding a new optional feature does not invalidate earlier results.
        """
        return self.model_dump(mode="json", exclude={"name", "description"}, exclude_none=True)


class EmbedderSpec(Frozen):
    dimensions: int
    query_prefix: str = ""
    document_prefix: str = ""


class RerankerSpec(Frozen):
    revision: str
    """The exact version on Hugging Face. Without it, other weights could appear behind the same name."""
    max_length: int


class GeneratorSpec(Frozen):
    min_ram_gb: int
    prompt_tokens_per_s: float | None = None
    output_tokens_per_s: float | None = None

    def fits(self, memory_gb: float) -> bool:
        """A computer sold with 16 GB often reports slightly less."""
        return memory_gb >= self.min_ram_gb * 0.95


class ModelRegistry(Frozen):
    generators: dict[str, GeneratorSpec]
    embedders: dict[str, EmbedderSpec]
    rerankers: dict[str, RerankerSpec] = {}

    def embedder(self, name: str) -> EmbedderSpec:
        if name not in self.embedders:
            # Guessing here would be dangerous: a missing query prefix lowers retrieval quality without any error.
            raise InvalidRequest(f"embedding model {name!r} is not described in config/models.yaml")
        return self.embedders[name]

    def reranker(self, name: str) -> RerankerSpec:
        if name not in self.rerankers:
            raise InvalidRequest(f"reranker {name!r} is not described in config/models.yaml")
        return self.rerankers[name]


_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


class PromptTemplate(Frozen):
    system: str
    user: str
    refusal: str
    """The exact sentence the model must use when the sources lack the answer. Shared by the prompt and the detector."""

    @model_validator(mode="after")
    def _placeholders(self) -> Self:
        """A misspelled one would send the model a prompt without sources, and it would answer all the same."""
        found = set(_PLACEHOLDER.findall(self.system + self.user))
        if unknown := found - {"refusal", "sources", "question"}:
            raise ValueError(f"unknown placeholder {', '.join(sorted(unknown))}; use sources, question and refusal")
        if missing := {"sources", "question"} - found:
            raise ValueError(f"the prompt needs {' and '.join('{{' + name + '}}' for name in sorted(missing))}")
        return self

    def render(self, **values: str) -> tuple[str, str]:
        """Fill {{placeholders}} in one pass.

        One pass matters. Replacing placeholders one after another would also expand a "{{question}}" that happens to
        sit inside an uploaded document.
        """
        filled = {"refusal": self.refusal, **values}

        def fill(template: str) -> str:
            return _PLACEHOLDER.sub(lambda match: filled[match[1]], template)

        return fill(self.system), fill(self.user)


class _User(Frozen):
    tenant: str
    groups: frozenset[str] = frozenset()
    operator: bool = False
    publisher: bool = False
    """Documents this person shares may be used to answer other people's questions."""


class UserDirectory(Frozen):
    """Seeded users standing in for a login system."""

    default_user: str
    users: dict[str, _User]

    def principal(self, user_id: str | None) -> Principal:
        user_id = user_id or self.default_user
        user = self.users.get(user_id)
        if user is None:
            raise UnknownUser("unknown user; the available users are listed in config/users.yaml")
        return Principal(user_id=user_id, tenant_id=user.tenant, groups=user.groups, operator=user.operator)

    def is_publisher(self, user_id: str) -> bool:
        user = self.users.get(user_id)
        return user is not None and user.publisher

    def publishers(self) -> list[str]:
        return sorted(name for name, user in self.users.items() if user.publisher)

    def memberships(self) -> dict[str, list[str]]:
        """Company and groups of everybody. With the readers of a document, this decides who may read it."""
        return {name: [user.tenant, *sorted(user.groups)] for name, user in self.users.items()}


class ConfigFiles:
    """Reads and validates the YAML files under config/."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    def pipeline(self, name: str) -> PipelineConfig:
        return self.load(PipelineConfig, "pipelines", name, extra={"name": name})

    def pipelines(self) -> list[PipelineConfig]:
        return [self.pipeline(path.stem) for path in sorted((self._directory / "pipelines").glob("*.yaml"))]

    def prompt(self, name: str) -> PromptTemplate:
        return self.load(PromptTemplate, "prompts", name)

    def models(self) -> ModelRegistry:
        return self.load(ModelRegistry, ".", "models")

    def users(self) -> UserDirectory:
        return self.load(UserDirectory, ".", "users")

    def load[T: BaseModel](self, model: type[T], folder: str, name: str, extra: dict[str, str] | None = None) -> T:
        """Read any configuration file. Packages above this one define their own models and load them through here."""
        # Pipeline names arrive in API requests, so they must never be able to walk out of the config folder.
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name):
            raise InvalidRequest(f"invalid configuration name {name!r}")
        path = self._directory / folder / f"{name}.yaml"
        if not path.is_file():
            available = ", ".join(sorted(p.stem for p in path.parent.glob("*.yaml"))) or "none"
            raise InvalidRequest(f"no configuration named {name!r}; available: {available}")
        try:
            return model.model_validate({**(yaml.safe_load(path.read_text("utf-8")) or {}), **(extra or {})})
        except (ValidationError, yaml.YAMLError) as error:
            raise InvalidRequest(f"{path.name} is not valid: {error}") from error
