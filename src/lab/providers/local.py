"""The default provider: language and embedding models from Ollama, rerankers in this process."""

from lab.core.config import ModelRegistry
from lab.providers.base import Footprint
from lab.providers.ollama import OllamaChat, OllamaClient, OllamaEmbedder
from lab.providers.reranker import CrossEncoderReranker


class LocalModels:
    def __init__(self, client: OllamaClient, registry: ModelRegistry) -> None:
        self.client = client
        self._registry = registry
        self._rerankers: dict[str, CrossEncoderReranker] = {}

    def chat(self, name: str) -> OllamaChat:
        return OllamaChat(self.client, name)

    def embedder(self, name: str) -> OllamaEmbedder:
        return OllamaEmbedder(self.client, name, self._registry.embedder(name))

    def reranker(self, name: str) -> CrossEncoderReranker:
        # Kept between requests, because loading the weights takes longer than using them.
        if name not in self._rerankers:
            self._rerankers[name] = CrossEncoderReranker(name, self._registry.reranker(name))
        return self._rerankers[name]

    def digest(self, name: str) -> str:
        return self.client.digest(name)

    def footprint(self, name: str) -> Footprint | None:
        for loaded in self.client.loaded():
            if loaded.name == name:
                share = loaded.gpu_bytes / loaded.size_bytes if loaded.size_bytes else 0.0
                return Footprint(memory_bytes=loaded.size_bytes, gpu_share=share, context_length=loaded.context_length)
        return None

    def release(self, name: str) -> None:
        self.client.unload(name)
