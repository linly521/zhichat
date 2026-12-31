"""Offline HTTP tests with a real disposable Chroma index and PDF parser."""

from contextlib import ExitStack
import gc
import importlib
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

_environment = (sys.modules.get("test_regressions")
                or sys.modules.get("tests.test_regressions")
                or importlib.import_module(f"{__package__}.test_regressions" if __package__ else "test_regressions"))

import chromadb
from fastapi.testclient import TestClient
from langchain_core.embeddings import Embeddings
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

import main
from ai.rag import chromaClient as rag
from api import knowledge_routes as knowledge
from core.config import settings


class SyntheticEmbeddings(Embeddings):
    def embed_documents(self, texts):
        return [[1.0] * 1024 for _ in texts]

    def embed_query(self, text):
        return [1.0] * 1024


def pdf_bytes():
    writer = PdfWriter()
    page = writer.add_blank_page(width=300, height=300)
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({
        NameObject("/F1"): writer._add_object(font),
    })})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 10 250 Td (Synthetic paid leave policy) Tj ET")
    page[NameObject("/Contents")] = writer._add_object(stream)
    output = BytesIO()
    writer.write(output)
    return output.getvalue()


class KnowledgeAPIRegressions(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.temporary = Path(self.resources.enter_context(tempfile.TemporaryDirectory(prefix="zhichat-knowledge-")))
        self.resources.enter_context(patch.object(settings, "CHROMA_PATH", self.temporary / "index"))
        self.resources.enter_context(patch.object(knowledge, "KNOWLEDGE_DIRECTORY", self.temporary / "files"))
        self.resources.enter_context(patch.object(settings, "DASHSCOPE_API_KEY", None))
        self.resources.enter_context(patch("socket.getaddrinfo", side_effect=AssertionError("Knowledge tests must stay offline")))
        self.clients = []
        original_client = chromadb.PersistentClient

        def persistent_client(*args, **kwargs):
            client = original_client(*args, **kwargs)
            self.clients.append(client)
            return client

        self.resources.enter_context(patch.object(rag.chromadb, "PersistentClient", side_effect=persistent_client))
        rag.get_vector_store.cache_clear()
        self.addCleanup(self.close_index)
        self.client = TestClient(main.app)
        self.addCleanup(self.client.close)

    def close_index(self):
        rag.get_vector_store.cache_clear()
        if self.clients and hasattr(self.clients[0], "close"):
            for client in reversed(self.clients):
                client.close()
        elif self.clients:
            from chromadb.api.shared_system_client import SharedSystemClient
            self.clients[0]._system.stop()
            SharedSystemClient.clear_system_cache()
        # Query workers may retain Rust collection objects until collection;
        # release them before Windows removes the temporary SQLite directory.
        self.clients.clear()
        gc.collect()

    def upload(self, name, content):
        return self.client.post("/knowledge/upload", files={"file": (name, content, "application/octet-stream")})

    def test_listing_without_index_or_key_is_empty_and_does_not_construct_embeddings(self):
        with patch.object(rag, "get_embeddings", side_effect=AssertionError("Listing cannot use embeddings")):
            self.assertEqual(self.client.get("/knowledge/documents").json(), {"documents": []})
            knowledge.KNOWLEDGE_DIRECTORY.mkdir()
            (knowledge.KNOWLEDGE_DIRECTORY / "Existing.md").write_text("Not imported", encoding="utf-8")
            self.assertEqual(self.client.get("/knowledge/documents").json(), {"documents": [{
                "filename": "Existing.md", "chunk_count": 0, "status": "not_imported",
            }]})
        self.assertFalse(settings.CHROMA_PATH.exists())

    def test_text_upload_is_persistent_idempotent_safe_basename_and_really_searchable(self):
        with patch.object(rag, "get_embeddings", return_value=SyntheticEmbeddings()):
            first = self.upload(r"C:\\private\\..\\Employee.md", b"Synthetic remote work policy")
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json(), {"filename": "Employee.md", "added": 1, "total": 1, "chunk_count": 1})
            again = self.upload("../../EMPLOYEE.md", b"Synthetic remote work policy")
            self.assertEqual(again.status_code, 200, again.text)
            self.assertEqual(again.json(), {"filename": "EMPLOYEE.md", "added": 0, "total": 1, "chunk_count": 1})
            drive_relative = self.upload("C:Employee.md", b"Synthetic remote work policy")
            self.assertEqual(drive_relative.status_code, 200, drive_relative.text)
            self.assertEqual(drive_relative.json(), {"filename": "Employee.md", "added": 0, "total": 1, "chunk_count": 1})
            search = self.client.post("/knowledge/search", json={"query": "remote", "limit": 1})
            self.assertEqual(search.status_code, 200, search.text)
            self.assertEqual(search.json(), {"results": [{
                "filename": "Employee.md", "page": None, "text": "Synthetic remote work policy",
            }]})
        # Metadata remains readable after credentials are removed.
        self.assertEqual(self.client.get("/knowledge/documents").json(), {"documents": [{
            "filename": "Employee.md", "chunk_count": 1, "status": "indexed",
        }]})

    def test_pdf_extraction_and_one_based_search_page_are_real(self):
        with patch.object(rag, "get_embeddings", return_value=SyntheticEmbeddings()):
            response = self.upload("Handbook.pdf", pdf_bytes())
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["chunk_count"], 1)
            result = self.client.post("/knowledge/search", json={"query": "paid leave", "limit": 10})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json(), {"results": [{
                "filename": "Handbook.pdf", "page": 1, "text": "Synthetic paid leave policy",
            }]})

    def test_upload_validation_and_missing_provider_report_real_errors(self):
        for filename, content, expected in (
            ("notes.exe", b"text", 422), ("empty.txt", b"  ", 422),
            ("bad.txt", b"\xff\xfe", 422), ("bad.pdf", b"not a PDF", 422),
            ("large.txt", b"x" * (knowledge.MAX_UPLOAD_BYTES + 1), 413),
        ):
            with self.subTest(filename=filename):
                response = self.upload(filename, content)
                self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(self.client.post("/knowledge/upload").status_code, 422)
        self.assertEqual(self.upload("valid.txt", b"Real text requiring an embedding provider").status_code, 503)
        self.assertFalse(settings.CHROMA_PATH.exists())
        self.assertEqual(self.client.post("/knowledge/search", json={"query": "anything"}).status_code, 503)

    def test_search_rejects_blank_query_and_limits_outside_one_to_ten(self):
        for payload in ({"query": " "}, {"query": "x", "limit": 0}, {"query": "x", "limit": 11}, {}):
            with self.subTest(payload=payload):
                response = self.client.post("/knowledge/search", json=payload)
                self.assertEqual(response.status_code, 422, response.text)


if __name__ == "__main__":
    unittest.main()
