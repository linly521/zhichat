"""Shared, configurable handbook splitting with the original document metadata."""

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from core.config import settings


def split_documents(documents: list[Document]) -> list[Document]:
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=settings.HANDBOOK_CHUNK_SIZE,
        chunk_overlap=settings.HANDBOOK_CHUNK_OVERLAP,
    )
    return splitter.split_documents(documents)
