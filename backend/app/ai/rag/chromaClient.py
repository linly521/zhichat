"""Lazy handbook storage. Importing this module never opens an index or calls a model."""
from functools import cache
from pathlib import Path

import chromadb
from chromadb.config import Settings as ChromaSettings
from langchain_chroma import Chroma
from langchain_community.embeddings import DashScopeEmbeddings
from langchain_ollama import OllamaEmbeddings

from core.config import settings

COLLECTION_NAME = "handbook"
PROVIDER_KEY = "zhichat_embedding_provider"
MODEL_KEY = "zhichat_embedding_model"


class HandbookNotImportedError(ValueError):
    """There is no handbook collection yet; listing it may return no rows."""


def check_collection(collection) -> None:
    metadata = collection.metadata or {}
    configured = {PROVIDER_KEY: settings.embedding_provider, MODEL_KEY: settings.EMBEDDING_MODEL}
    for key, value in configured.items():
        if metadata.get(key) is not None and metadata[key] != value:
            raise ValueError("The handbook index uses a different embedding model. Select its original model or a separate CHROMA_PATH.")
    # Legacy indexes remain readable without changing their metadata.
    expected = {"text-embedding-v3": 1024, "text-embedding-v2": 1536, "bge-m3": 1024}.get(settings.EMBEDDING_MODEL)
    if expected and collection.count():
        sample = collection.get(limit=1, include=["embeddings"])["embeddings"]
        if sample is not None and len(sample) and len(sample[0]) != expected:
            raise ValueError("The handbook index dimension does not match the configured embedding model.")


def get_collection(create: bool = False):
    if not create and not settings.CHROMA_PATH.exists():
        raise HandbookNotImportedError("Import the employee handbook before searching it.")
    client = chromadb.PersistentClient(
        path=str(settings.CHROMA_PATH),
        settings=ChromaSettings(anonymized_telemetry=False),
    )
    try:
        collection = client.get_collection(COLLECTION_NAME)
    except chromadb.errors.NotFoundError:
        if not create:
            raise HandbookNotImportedError("Import the employee handbook before searching it.") from None
        collection = client.create_collection(COLLECTION_NAME, metadata={
            PROVIDER_KEY: settings.embedding_provider,
            MODEL_KEY: settings.EMBEDDING_MODEL,
        })
    check_collection(collection)
    return client, collection


@cache
def get_embeddings():
    if settings.embedding_provider == "ollama":
        kwargs = {"model": settings.EMBEDDING_MODEL}
        if settings.OLLAMA_BASE_URL:
            kwargs["base_url"] = settings.OLLAMA_BASE_URL
        return OllamaEmbeddings(**kwargs)
    if not settings.DASHSCOPE_API_KEY:
        raise ValueError("Set DASHSCOPE_API_KEY before using handbook search.")
    return DashScopeEmbeddings(
        model=settings.EMBEDDING_MODEL, dashscope_api_key=settings.DASHSCOPE_API_KEY,
    )


@cache
def get_vector_store(create: bool = False):
    embeddings = get_embeddings()
    client, _ = get_collection(create=create)
    return Chroma(
        collection_name=COLLECTION_NAME, client=client,
        embedding_function=embeddings, create_collection_if_not_exists=False,
    )


def reset_collection() -> None:
    """Replace only the handbook collection and discard cached store wrappers."""
    client = chromadb.PersistentClient(
        path=str(settings.CHROMA_PATH),
        settings=ChromaSettings(anonymized_telemetry=False),
    )
    get_vector_store.cache_clear()
    try:
        client.delete_collection(COLLECTION_NAME)
    except chromadb.errors.NotFoundError:
        pass
    client.create_collection(COLLECTION_NAME, metadata={
        PROVIDER_KEY: settings.embedding_provider,
        MODEL_KEY: settings.EMBEDDING_MODEL,
    })


def document_key(document) -> str:
    """Compare old random-ID chunks and new chunks using the same identity."""
    import hashlib
    import json
    source = Path(str(document.metadata.get("source", "")).replace("\\", "/")).name.casefold()
    text = " ".join(document.page_content.split())
    value = [source, str(document.metadata.get("page", "")), text]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode("utf-8")).hexdigest()


def import_documents(documents) -> dict[str, int]:
    # Validate credentials before creating a new collection.
    get_embeddings()
    _, collection = get_collection(create=True)
    from langchain_core.documents import Document
    known = set()
    total = collection.count()
    for offset in range(0, total, 500):
        batch = collection.get(offset=offset, limit=500, include=["documents", "metadatas"])
        for content, metadata in zip(batch["documents"], batch["metadatas"]):
            known.add(document_key(Document(page_content=content or "", metadata=metadata or {})))
    additions, ids = [], []
    for document in documents:
        key = document_key(document)
        if key not in known:
            known.add(key)
            additions.append(document)
            ids.append(key)
    store = get_vector_store(create=True)
    for start in range(0, len(additions), 64):
        store.add_documents(additions[start:start + 64], ids=ids[start:start + 64])
    return {"added": len(additions), "total": collection.count()}
