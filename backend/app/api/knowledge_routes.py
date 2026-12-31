"""Knowledge APIs use the same persistent handbook index as the OA tool."""

from collections import Counter
from io import BytesIO
import logging
from ntpath import basename
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, File, HTTPException, UploadFile
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pydantic import BaseModel, Field, field_validator
from pypdf import PdfReader
from starlette.concurrency import run_in_threadpool

from ai.rag import chromaClient as rag
from core.config import BACKEND_DIR

logger = logging.getLogger(__name__)
knowledge_router = APIRouter(prefix="/knowledge", tags=["knowledge"])
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
SUPPORTED_SUFFIXES = {".pdf", ".txt", ".md"}
KNOWLEDGE_DIRECTORY = BACKEND_DIR / "resource"
KNOWLEDGE_FAILURE = "知识库服务暂不可用，请检查向量模型配置和索引后重试。"
_ingest_lock = Lock()


class SearchInput(BaseModel):
    query: str = Field(min_length=1, max_length=10000)
    limit: int = Field(default=5, ge=1, le=10)

    @field_validator("query")
    @classmethod
    def nonblank_query(cls, value: str):
        if not value.strip():
            raise ValueError("Query cannot be blank")
        return value.strip()


def source_filename(source) -> str:
    # ntpath handles both slash styles and drive-relative names on any OS.
    return basename(str(source or "")).strip()


def indexed_counts() -> dict[str, tuple[str, int]]:
    try:
        _, collection = rag.get_collection()
    except rag.HandbookNotImportedError:
        return {}
    counts = Counter()
    names = {}
    for offset in range(0, collection.count(), 500):
        batch = collection.get(offset=offset, limit=500, include=["metadatas"])
        for metadata in batch["metadatas"]:
            filename = source_filename((metadata or {}).get("source")) or "未知来源"
            key = filename.casefold()
            names.setdefault(key, filename)
            counts[key] += 1
    return {key: (names[key], count) for key, count in counts.items()}


def list_documents():
    counts = indexed_counts()
    documents = {
        key: {"filename": name, "chunk_count": count, "status": "indexed"}
        for key, (name, count) in counts.items()
    }
    if KNOWLEDGE_DIRECTORY.exists():
        for path in sorted(KNOWLEDGE_DIRECTORY.rglob("*")):
            if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES:
                documents.setdefault(path.name.casefold(), {
                    "filename": path.name, "chunk_count": 0, "status": "not_imported",
                })
    return {"documents": sorted(documents.values(), key=lambda item: item["filename"].casefold())}


@knowledge_router.get("/documents")
async def documents():
    try:
        # Listing reads collection metadata; it does not initialize embeddings.
        return await run_in_threadpool(list_documents)
    except Exception as exc:
        logger.warning("Knowledge listing failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail=KNOWLEDGE_FAILURE) from exc


def extract_chunks(filename: str, content: bytes):
    if Path(filename).suffix.lower() == ".pdf":
        reader = PdfReader(BytesIO(content))
        pages = [Document(page_content=page.extract_text() or "", metadata={"source": filename, "page": index})
                 for index, page in enumerate(reader.pages)]
    else:
        pages = [Document(page_content=content.decode("utf-8-sig"), metadata={"source": filename})]
    chunks = RecursiveCharacterTextSplitter(chunk_size=100, chunk_overlap=20).split_documents(pages)
    return [chunk for chunk in chunks if chunk.page_content.strip()]


def ingest(filename: str, chunks):
    # In-process uploads cannot both pass the same deduplication snapshot.
    with _ingest_lock:
        result = rag.import_documents(chunks)
        count = indexed_counts().get(filename.casefold(), (filename, 0))[1]
    return {"filename": filename, **result, "chunk_count": count}


@knowledge_router.post("/upload")
async def upload(file: UploadFile = File(...)):
    try:
        filename = source_filename(file.filename)
        if (not filename or filename in {".", ".."}
                or any(ord(char) < 32 for char in filename)
                or Path(filename).suffix.lower() not in SUPPORTED_SUFFIXES):
            raise HTTPException(status_code=422, detail="请选择 PDF、TXT 或 Markdown 文件。")
        content = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="文件大小不能超过 10 MB。")
        try:
            chunks = await run_in_threadpool(extract_chunks, filename, content)
        except Exception as exc:
            raise HTTPException(status_code=422, detail="无法读取文件，请上传有效的 PDF 或 UTF-8 文本文件。") from exc
        if not chunks:
            raise HTTPException(status_code=422, detail="文件中没有可索引的文本内容。")
        try:
            return await run_in_threadpool(ingest, filename, chunks)
        except Exception as exc:
            logger.warning("Knowledge import failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail=KNOWLEDGE_FAILURE) from exc
    finally:
        await file.close()


@knowledge_router.post("/search")
async def search(user: SearchInput):
    try:
        store = await run_in_threadpool(rag.get_vector_store)
        matches = await store.asimilarity_search(user.query, k=user.limit)
        results = []
        for match in matches:
            page = match.metadata.get("page")
            results.append({
                "filename": source_filename(match.metadata.get("source")) or "未知来源",
                "page": page + 1 if isinstance(page, int) and not isinstance(page, bool) and page >= 0 else None,
                "text": match.page_content,
            })
        return {"results": results}
    except Exception as exc:
        logger.warning("Knowledge search failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail=KNOWLEDGE_FAILURE) from exc
