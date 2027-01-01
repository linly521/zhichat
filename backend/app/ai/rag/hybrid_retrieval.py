"""Hybrid handbook retrieval: cached BM25 recall, cosine gate, reranking and context stitching."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import logging
import math
import re
from threading import Lock

import httpx
from rank_bm25 import BM25Okapi

from ai.rag import chromaClient as rag
from core.config import settings

logger = logging.getLogger(__name__)
RERANK_URL = "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank"
RRF_K = 60
# Stitched passages sharing this much vocabulary are the same prose seen twice.
DUPLICATE_OVERLAP = 0.85


@dataclass
class RetrievedChunk:
    id: str
    text: str
    metadata: dict
    vector_score: float | None = None
    bm25_score: float | None = None
    rerank_score: float | None = None
    page: int | None = None


@dataclass
class _BM25Index:
    key: tuple
    count: int
    chunks: list[RetrievedChunk]
    model: BM25Okapi | None
    rows: list[tuple[str, str, dict]] = field(default_factory=list)
    positions: dict[str, int] = field(default_factory=dict)


@dataclass
class _Candidate:
    chunk: RetrievedChunk
    rrf_score: float = 0.0


_bm25_cache: _BM25Index | None = None
_bm25_lock = Lock()
_diagnostics: ContextVar[dict | None] = ContextVar("retrieval_diagnostics", default=None)


@contextmanager
def capture_retrieval_diagnostics():
    """Expose per-call candidate similarity to evaluation without changing results."""
    diagnostics = {"max_candidate_similarity": None}
    token = _diagnostics.set(diagnostics)
    try:
        yield diagnostics
    finally:
        _diagnostics.reset(token)


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _chunk(identifier, text, metadata) -> RetrievedChunk:
    metadata = dict(metadata or {})
    page = metadata.get("page")
    if not isinstance(page, int) or isinstance(page, bool) or page < 0:
        page = None
    return RetrievedChunk(id=identifier, text=text or "", metadata=metadata, page=page)


def _get_bm25_index(collection) -> _BM25Index:
    global _bm25_cache
    # Chroma returns fresh Collection wrappers for the same persistent UUID.
    key = (str(settings.CHROMA_PATH), getattr(collection, "id", id(collection)))
    with _bm25_lock:
        count = collection.count()
        if _bm25_cache is not None and _bm25_cache.key == key and _bm25_cache.count == count:
            return _bm25_cache
        data = collection.get(include=["documents", "metadatas"])
        chunks = [
            _chunk(identifier, text, metadata)
            for identifier, text, metadata in zip(
                data["ids"], data["documents"], data["metadatas"], strict=True,
            )
        ]
        corpus = [_tokens(chunk.text) for chunk in chunks]
        # BM25 cannot initialize an empty corpus or score an entirely tokenless one.
        model = BM25Okapi(corpus) if any(corpus) else None
        rows = [
            (identifier, text, metadata)
            for identifier, text, metadata in zip(
                data["ids"], data["documents"], data["metadatas"], strict=True,
            )
        ]
        _bm25_cache = _BM25Index(
            key, len(chunks), chunks, model,
            rows=rows, positions={identifier: position for position, identifier in enumerate(data["ids"])},
        )
        return _bm25_cache


def _normalize(vector) -> list[float]:
    values = [float(value) for value in vector]
    if not values or not all(math.isfinite(value) for value in values):
        raise ValueError("Embedding must contain finite values")
    norm = math.hypot(*values)
    return [value / norm for value in values] if norm else [0.0] * len(values)


def _cosine(normalized_query: list[float], vector) -> float:
    normalized_document = _normalize(vector)
    if len(normalized_query) != len(normalized_document):
        raise ValueError("Query and document embedding dimensions differ")
    score = math.fsum(left * right for left, right in zip(normalized_query, normalized_document))
    return max(-1.0, min(1.0, score))


def _first_row(data: dict, key: str) -> list:
    values = data.get(key)
    # Chroma embeddings may be NumPy arrays; avoid array truth-value checks.
    return list(values[0]) if values is not None and len(values) else []


def _stitch_text(chunk: RetrievedChunk, index: _BM25Index | None) -> str:
    """Join same-page neighbours so a sentence sliced at 100 characters reads whole again."""
    window = settings.RETRIEVAL_CONTEXT_NEIGHBORS
    position = index.positions.get(chunk.id) if index is not None and window > 0 else None
    if position is None:
        return chunk.text
    source = chunk.metadata.get("source")
    page = chunk.metadata.get("page")
    neighbours = [position]
    for step in (-1, 1):
        cursor = position + step
        while 0 <= cursor < len(index.rows) and abs(cursor - position) <= window:
            metadata = index.rows[cursor][2] or {}
            if metadata.get("source") == source and metadata.get("page") == page:
                neighbours.append(cursor)
            else:
                break
            cursor += step
    neighbours.sort()
    return " ".join(" ".join(index.rows[item][1].split()) for item in neighbours) or chunk.text


def _rerank(query: str, candidates: list[_Candidate], final_k: int,
            documents: list[str]) -> list[RetrievedChunk]:
    fallback = sorted(candidates, key=lambda item: item.rrf_score, reverse=True)
    if not settings.RERANK_ENABLED or not settings.DASHSCOPE_API_KEY:
        reason = "disabled" if not settings.RERANK_ENABLED else "missing API key"
        logger.warning("Handbook reranking unavailable (%s); using RRF", reason)
        return [item.chunk for item in fallback[:final_k]]
    try:
        response = httpx.post(
            RERANK_URL,
            headers={
                "Authorization": f"Bearer {settings.DASHSCOPE_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": settings.RERANK_MODEL,
                # Score the stitched passage: a 100-character slice hides the answer from the model.
                "input": {"query": query, "documents": documents},
                "parameters": {"return_documents": False, "top_n": min(final_k, len(candidates))},
            },
            timeout=settings.RERANK_TIMEOUT_SECONDS,
        )
        if response.status_code != 200:
            raise ValueError("Unexpected reranking status")
        results = response.json()["output"]["results"]
        if not isinstance(results, list) or len(results) != min(final_k, len(candidates)):
            raise ValueError("Incomplete reranking results")
        ranked = []
        seen = set()
        for result in results:
            index = result["index"]
            score = result["relevance_score"]
            if (not isinstance(index, int) or isinstance(index, bool)
                    or not 0 <= index < len(candidates) or index in seen
                    or not isinstance(score, (int, float)) or isinstance(score, bool)
                    or not math.isfinite(score)):
                raise ValueError("Invalid reranking result")
            seen.add(index)
            ranked.append((candidates[index].chunk, float(score)))
        ranked.sort(key=lambda item: item[1], reverse=True)
        for chunk, score in ranked:
            chunk.rerank_score = score
        return [chunk for chunk, _ in ranked[:final_k]]
    except Exception as exc:
        # Never include provider bodies, queries, credentials or exception messages.
        logger.warning("Handbook reranking failed (%s); using RRF", type(exc).__name__)
        return [item.chunk for item in fallback[:final_k]]


def _expand_context(chunks: list[RetrievedChunk], index: _BM25Index) -> list[RetrievedChunk]:
    """Return each selected chunk with its same-page neighbours stitched in, without repeats."""
    if settings.RETRIEVAL_CONTEXT_NEIGHBORS <= 0 or not chunks:
        return chunks
    expanded: list[RetrievedChunk] = []
    emitted: list[set[str]] = []
    for chunk in chunks:
        text = _stitch_text(chunk, index)
        if not text:
            continue
        words = set(_tokens(text))
        # Neighbouring picks stitch into nearly the same sentence; keep one copy of the prose.
        if words and any(_containment(words, seen) >= DUPLICATE_OVERLAP for seen in emitted):
            continue
        emitted.append(words)
        expanded.append(RetrievedChunk(
            id=chunk.id, text=text, metadata=dict(chunk.metadata),
            vector_score=chunk.vector_score, bm25_score=chunk.bm25_score,
            rerank_score=chunk.rerank_score, page=chunk.page,
        ))
    return expanded


def _containment(words: set[str], other: set[str]) -> float:
    if not words or not other:
        return 0.0
    return len(words & other) / min(len(words), len(other))


def retrieve_handbook(query: str, final_k: int | None = None) -> list[RetrievedChunk]:
    """Recall by vector and BM25, reject unrelated chunks, then rerank or use RRF."""
    diagnostics = _diagnostics.get()
    if diagnostics is not None:
        diagnostics["max_candidate_similarity"] = None
    limit = settings.RETRIEVAL_FINAL_K if final_k is None else final_k
    if not query.strip() or limit <= 0:
        return []
    _, collection = rag.get_collection()
    index = _get_bm25_index(collection)
    if not index.chunks:
        return []
    embeddings = rag.get_embeddings()
    query_vector = embeddings.embed_query(query)
    normalized_query = _normalize(query_vector)
    candidates: dict[str, _Candidate] = {}
    vector_k = min(settings.RETRIEVAL_VECTOR_K, index.count)
    if vector_k > 0:
        data = collection.query(
            query_embeddings=[query_vector], n_results=vector_k,
            include=["documents", "metadatas", "embeddings"],
        )
        ids = _first_row(data, "ids")
        vectors = _first_row(data, "embeddings")
        vector_chunks = []
        for position, (identifier, text, metadata) in enumerate(zip(
            ids, _first_row(data, "documents"), _first_row(data, "metadatas"), strict=True,
        )):
            chunk = _chunk(identifier, text, metadata)
            if position < len(vectors) and vectors[position] is not None:
                chunk.vector_score = _cosine(normalized_query, vectors[position])
            vector_chunks.append(chunk)
        # Rank with cosine rather than relying on the collection's distance space.
        vector_chunks.sort(key=lambda chunk: chunk.vector_score if chunk.vector_score is not None else -math.inf,
                           reverse=True)
        for rank, chunk in enumerate(vector_chunks, 1):
            candidates[chunk.id] = _Candidate(chunk, 1.0 / (RRF_K + rank))
    if index.model is not None and settings.RETRIEVAL_BM25_K > 0:
        scores = index.model.get_scores(_tokens(query))
        positions = sorted((position for position, score in enumerate(scores) if score > 0),
                           key=lambda position: scores[position], reverse=True)
        for rank, position in enumerate(positions[:settings.RETRIEVAL_BM25_K], 1):
            stored = index.chunks[position]
            if stored.id not in candidates:
                candidates[stored.id] = _Candidate(_chunk(stored.id, stored.text, stored.metadata))
            candidate = candidates[stored.id]
            candidate.chunk.bm25_score = float(scores[position])
            candidate.rrf_score += 1.0 / (RRF_K + rank)
    missing = [item.chunk for item in candidates.values() if item.chunk.vector_score is None]
    if missing:
        # One batch includes every BM25-only candidate, even those later rejected.
        vectors = embeddings.embed_documents([chunk.text for chunk in missing])
        for chunk, vector in zip(missing, vectors, strict=True):
            chunk.vector_score = _cosine(normalized_query, vector)
    if diagnostics is not None:
        diagnostics["max_candidate_similarity"] = max(
            (item.chunk.vector_score for item in candidates.values()), default=None,
        )
        diagnostics["pool"] = [
            (item.chunk.page, item.chunk.text) for item in candidates.values()
        ]
    filtered = [item for item in candidates.values()
                if item.chunk.vector_score is not None
                and item.chunk.vector_score >= settings.RETRIEVAL_MIN_SIMILARITY]
    if not filtered:
        return []
    if diagnostics is not None:
        diagnostics["filtered"] = [(item.chunk.page, item.chunk.text) for item in filtered]
    ranked = _rerank(query, filtered, limit, [_stitch_text(item.chunk, index) for item in filtered])
    if diagnostics is not None:
        diagnostics["selected"] = [(chunk.page, chunk.text) for chunk in ranked]
    return _expand_context(ranked, index)


async def aretrieve_handbook(query: str, final_k: int | None = None) -> list[RetrievedChunk]:
    """Keep index reads, embedding calls and HTTP requests off the event loop."""
    return await asyncio.to_thread(retrieve_handbook, query, final_k=final_k)
