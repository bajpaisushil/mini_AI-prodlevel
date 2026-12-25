"""The composition root: the one place that decides which concrete classes are used.

Everything else receives what it needs as arguments. Tests build the same object with fake models, which is why the
test suite needs neither Ollama nor a network connection.
"""

from collections.abc import Sequence
from functools import cache
from pathlib import Path

from lab.core import host
from lab.core.config import ConfigFiles, IndexConfig, PipelineConfig, Settings, fingerprint
from lab.core.errors import LabError, ModelNotInstalled
from lab.core.types import Principal
from lab.guardrails import rules
from lab.guardrails.guard import Guard
from lab.guardrails.policy import GuardrailPolicy
from lab.observability.trace import Trace
from lab.providers.base import ModelProvider
from lab.providers.local import LocalModels
from lab.providers.ollama import OllamaClient
from lab.rag.pipeline import MAX_QUESTION_CHARS, RagPipeline
from lab.retrieval.ingest import Index, Ingested, Ingestor
from lab.retrieval.search import Retriever
from lab.routing.policy import RoutingPolicy
from lab.routing.router import Router
from lab.storage.cache import AnswerCache
from lab.storage.db import Database
from lab.storage.documents import DocumentStore
from lab.storage.judgements import JudgementStore
from lab.storage.runs import RunStore
from lab.storage.traces import TraceStore
from lab.storage.vectors import VectorIndex


@cache
def code_version() -> str:
    """A hash of the program code that takes part in an answer.

    It is not in the `config_id`, because the same settings are the same configuration in every version of the program.
    But an evaluation must not take over the answers that other code gave, or a gate would pass a change without having
    tried it. The code for grading is left out: a corrected grader can still work with earlier answers.
    """
    package = Path(__file__).parent
    parts = ("core", "guardrails", "providers", "rag", "retrieval", "routing", "storage", "corpus.py", "services.py")
    files = [
        file for part in parts for file in ([package / part] if part.endswith(".py") else (package / part).rglob("*"))
    ]
    return fingerprint(
        {str(file.relative_to(package)): file.read_text("utf-8") for file in files if file.suffix in (".py", ".sql")}
    )


class Services:
    def __init__(self, settings: Settings, models: ModelProvider | None = None) -> None:
        self.settings = settings
        self.files = ConfigFiles(settings.config_dir)
        self.registry = self.files.models()
        self.users = self.files.users()
        self.ollama = OllamaClient(settings.ollama_url, settings.ollama_timeout_s)
        self.models = models or LocalModels(self.ollama, self.registry)

        self.db = Database(self._data("lab.db"))
        self.vectors = VectorIndex(self._data("vectors"))
        self.documents = DocumentStore(self.db)
        self.traces = TraceStore(self.db)
        self.runs = RunStore(self.db)
        self.judgements = JudgementStore(self.db)
        self.cache = AnswerCache(self.db)
        self._model_failures: dict[str, tuple[float, str]] = {}
        self.ingestor = Ingestor(
            self.db,
            self.documents,
            self.vectors,
            max_bytes=settings.max_upload_mb * 2**20,
            max_pages=settings.max_pdf_pages,
        )
        self.retriever = Retriever(self.documents, self.vectors)

    def index(self, config: IndexConfig) -> Index:
        name = config.embedding_model
        embedder = self.models.embedder(name)
        return Index.of(config, embedder, self.registry.embedder(name), self.models.digest(name))

    def pipeline(self, name: str | None = None) -> RagPipeline:
        return self.build(self._config(name))

    def pipeline_for(self, principal: Principal, question: str, name: str | None = None) -> RagPipeline:
        """The pipeline that answers a question. If it cannot be built, say because Ollama is not running, the request
        still leaves a trace, like every other request that failed."""
        config = self._config(name)
        try:
            return self.build(config)
        except LabError as error:
            trace = Trace()
            self.traces.save(
                trace,
                principal,
                pipeline=config.name,
                config_id="",
                index_id="",
                question=question[:MAX_QUESTION_CHARS],
                answer=None,
                status="error",
                error_code=error.code,
                error_message=error.message,
            )
            error.details["trace_id"] = trace.id
            raise

    def add_document(
        self,
        principal: Principal,
        file_name: str,
        data: bytes,
        pipeline: str | None = None,
        readers: Sequence[str] = (),
    ) -> Ingested:
        """Store a file and make it searchable. By default only its owner can find it."""
        chosen, *others = self.indexes_for_uploads(pipeline)
        added = self.ingestor.ingest(principal, file_name, data, chosen, readers)
        for index in others:
            self.ingestor.ingest(principal, file_name, data, index, readers)
        return added

    def indexes_for_uploads(self, pipeline: str | None = None) -> list[Index]:
        """The index of the chosen pipeline, and that of the default one if it is a different one.

        A search refuses to work while a document is missing from its index. An upload for an experiment alone would
        therefore stop the pipeline that everybody uses.
        """
        chosen = self.index_of(pipeline)
        try:
            default = self.index_of()
        except ModelNotInstalled:
            return [chosen]  # nobody can use the default pipeline then
        return [chosen] if default.id == chosen.id else [chosen, default]

    def search(self, name: str | None = None) -> RagPipeline:
        """For everything that only searches. The language model of the pipeline does not have to be installed."""
        return self.build(self._config(name), search_only=True)

    def index_of(self, name: str | None = None) -> Index:
        """Where a pipeline looks for passages, for everything that only stores or lists them."""
        return self.index(self._config(name).index)

    def default_pipeline(self) -> PipelineConfig:
        """What answers a question if nobody chose a pipeline: "everyday", or "light" if its model would not fit."""
        if self.settings.default_pipeline != "auto":
            return self.files.pipeline(self.settings.default_pipeline)
        everyday = self.files.pipeline("everyday")
        spec = self.registry.generators.get(everyday.generation.model)
        return everyday if spec is None or spec.fits(host.memory_gb()) else self.files.pipeline("light")

    def build(self, config: PipelineConfig, *, search_only: bool = False) -> RagPipeline:
        """Resolve a configuration to exact weights and prompt text, and give that combination an id.

        With `search_only` the id contains just what can change a search result, and no language model is needed.
        """
        prompt = self.files.prompt(config.generation.prompt)
        index = self.index(config.index)
        model = config.generation.model
        identity: dict[str, object] = {
            "index": index.id,
            "query_prefix": self.registry.embedder(config.index.embedding_model).query_prefix,
        }
        if search_only:
            identity["search"] = config.retrieval.model_dump(mode="json")
        else:
            identity |= {"pipeline": config.behaviour(), "prompt": prompt.model_dump()}
        guard = router = None
        if config.guardrails and not search_only:
            guardrails = self.files.load(GuardrailPolicy, "guardrails", config.guardrails)
            guard = Guard(guardrails, self.users.is_publisher)
            identity["guardrails"] = [guardrails.model_dump(mode="json"), rules.VERSION, self.users.publishers()]
        if config.routing and not search_only:
            routing = self.files.load(RoutingPolicy, "routing", config.routing)
            router = Router(routing, model, self.models, self.registry, host.memory_gb(), self._model_failures)
            identity["routing"] = routing.model_dump(mode="json")
            # One of several models may be missing, since another can take over. Having none is an error.
            identity["generator"] = self._digests((model, *routing.models))
        elif not search_only:
            identity["generator"] = self.models.digest(model)
        reranker = config.retrieval.reranker
        if reranker:
            identity["reranker"] = self.registry.reranker(reranker).model_dump(mode="json")
        return RagPipeline(
            config=config,
            config_id=fingerprint(identity),
            ingredients={name: fingerprint(part) for name, part in identity.items() if name != "pipeline"}
            | {"code": code_version()},
            index=index,
            prompt=prompt,
            chat=self.models.chat(model),
            retriever=self.retriever,
            reranker=self.models.reranker(reranker) if reranker else None,
            traces=self.traces,
            guard=guard,
            router=router,
            cache=self.cache,
        )

    def _config(self, name: str | None) -> PipelineConfig:
        return self.files.pipeline(name) if name else self.default_pipeline()

    def _digests(self, names: tuple[str, ...]) -> dict[str, str | None]:
        found: dict[str, str | None] = {}
        for name in names:
            try:
                found[name] = self.models.digest(name)
            except ModelNotInstalled as error:
                found[name], missing = None, error
        if not any(found.values()):
            raise missing
        return found

    def _data(self, name: str) -> Path:
        return self.settings.data_dir / name
