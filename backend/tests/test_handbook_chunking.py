"""Offline handbook chunking and settings validation tests."""

from contextlib import ExitStack
import importlib
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from langchain_core.documents import Document
from pydantic import ValidationError


BACKEND = Path(__file__).resolve().parents[1]
APP_PATH = str(BACKEND / "app")
APP_PATH_INSERTED = APP_PATH not in sys.path
if APP_PATH_INSERTED:
    sys.path.insert(0, APP_PATH)


def tearDownModule():
    if APP_PATH_INSERTED:
        sys.path.remove(APP_PATH)


class HandbookChunkingTests(unittest.TestCase):
    def setUp(self):
        # Wait until discovery has prepared the other suites' disposable settings.
        self.chunking = importlib.import_module("ai.rag.handbook_chunking")
        self.settings = self.chunking.settings
        self.Settings = importlib.import_module("core.config").Settings
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.resources.enter_context(patch.object(self.settings, "HANDBOOK_CHUNK_SIZE", 350))
        self.resources.enter_context(patch.object(self.settings, "HANDBOOK_CHUNK_OVERLAP", 50))
        self.resources.enter_context(patch(
            "socket.getaddrinfo", side_effect=AssertionError("Chunking tests must stay offline"),
        ))
        self.document = Document(
            page_content=(
                "Employees should review the handbook before requesting annual leave. "
                "Managers explain the policy and help each team plan its work fairly. "
            ) * 15,
            metadata={"source": "EmployeeHandbook.pdf", "page": 7, "department": "People"},
        )

    def test_long_text_is_split_into_larger_nonempty_chunks_with_metadata(self):
        chunks = self.chunking.split_documents([self.document])

        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertTrue(chunk.page_content.strip())
            self.assertLessEqual(
                len(chunk.page_content),
                self.settings.HANDBOOK_CHUNK_SIZE + self.settings.HANDBOOK_CHUNK_OVERLAP,
            )
            self.assertEqual(chunk.metadata, self.document.metadata)
        self.assertEqual(self.document.metadata["source"], "EmployeeHandbook.pdf")
        self.assertEqual(self.document.metadata["page"], 7)

    def test_splitter_uses_configured_chunk_size_and_overlap(self):
        larger_chunks = self.chunking.split_documents([self.document])
        with patch.object(self.settings, "HANDBOOK_CHUNK_SIZE", 180), patch.object(
            self.settings, "HANDBOOK_CHUNK_OVERLAP", 30,
        ):
            smaller_chunks = self.chunking.split_documents([self.document])
            self.assertTrue(all(len(chunk.page_content) <= 180 + 30 for chunk in smaller_chunks))
        self.assertGreater(len(smaller_chunks), len(larger_chunks))

    def test_settings_default_to_350_characters_and_50_overlap(self):
        with patch.dict(os.environ, {}, clear=True):
            settings = self.Settings(_env_file=None)
        self.assertEqual(settings.HANDBOOK_CHUNK_SIZE, 350)
        self.assertEqual(settings.HANDBOOK_CHUNK_OVERLAP, 50)

    def test_settings_reject_nonpositive_chunk_size(self):
        for size in (0, -1):
            with self.subTest(size=size), self.assertRaises(ValidationError):
                self.Settings(_env_file=None, HANDBOOK_CHUNK_SIZE=size, HANDBOOK_CHUNK_OVERLAP=0)

    def test_settings_reject_negative_or_excessive_overlap(self):
        for overlap in (-1, 350, 351):
            with self.subTest(overlap=overlap), self.assertRaises(ValidationError):
                self.Settings(_env_file=None, HANDBOOK_CHUNK_SIZE=350, HANDBOOK_CHUNK_OVERLAP=overlap)

    def test_settings_allow_zero_overlap_and_small_chunks(self):
        settings = self.Settings(_env_file=None, HANDBOOK_CHUNK_SIZE=1, HANDBOOK_CHUNK_OVERLAP=0)
        self.assertEqual(settings.HANDBOOK_CHUNK_SIZE, 1)
        self.assertEqual(settings.HANDBOOK_CHUNK_OVERLAP, 0)


if __name__ == "__main__":
    unittest.main()
