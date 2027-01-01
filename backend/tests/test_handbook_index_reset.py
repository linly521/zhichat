"""Offline collection reset tests; no persistent client or embedding model is used."""

from contextlib import ExitStack
import importlib
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch


APP_PATH = str(Path(__file__).resolve().parents[1] / "app")
_added_app_path = APP_PATH not in sys.path
if _added_app_path:
    sys.path.insert(0, APP_PATH)


def tearDownModule():
    if _added_app_path and APP_PATH in sys.path:
        sys.path.remove(APP_PATH)


class HandbookCollectionResetTests(unittest.TestCase):
    def setUp(self):
        # Discovery loads the disposable regression environment before setUp.
        self.rag = importlib.import_module("ai.rag.chromaClient")
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.client = Mock()
        self.persistent_client = self.resources.enter_context(patch.object(
            self.rag.chromadb, "PersistentClient", return_value=self.client,
        ))
        self.resources.enter_context(patch(
            "socket.getaddrinfo", side_effect=AssertionError("Reset tests must stay offline"),
        ))
        self.rag.get_vector_store.cache_clear()
        self.addCleanup(self.rag.get_vector_store.cache_clear)

    def test_reset_replaces_only_handbook_and_discards_cached_stores(self):
        with patch.object(self.rag, "get_embeddings"), patch.object(
            self.rag, "get_collection", return_value=(self.client, Mock()),
        ), patch.object(self.rag, "Chroma"):
            self.rag.get_vector_store()
            self.rag.get_vector_store(create=True)
        self.assertEqual(self.rag.get_vector_store.cache_info().currsize, 2)

        # Even an index with incompatible old metadata must be replaceable.
        with patch.object(self.rag, "get_collection", side_effect=AssertionError(
            "Reset must not validate the old collection",
        )), patch.object(self.rag, "get_embeddings", side_effect=AssertionError(
            "Reset must not construct embeddings",
        )):
            self.rag.reset_collection()

        self.assertEqual(self.rag.get_vector_store.cache_info().currsize, 0)
        self.assertEqual(self.persistent_client.call_args.kwargs["path"], str(self.rag.settings.CHROMA_PATH))
        self.assertFalse(self.persistent_client.call_args.kwargs["settings"].anonymized_telemetry)
        self.assertEqual(self.client.method_calls, [
            call.delete_collection(self.rag.COLLECTION_NAME),
            call.create_collection(self.rag.COLLECTION_NAME, metadata={
                self.rag.PROVIDER_KEY: self.rag.settings.embedding_provider,
                self.rag.MODEL_KEY: self.rag.settings.EMBEDDING_MODEL,
            }),
        ])

    def test_missing_collection_is_created_empty(self):
        self.client.delete_collection.side_effect = self.rag.chromadb.errors.NotFoundError("missing")

        self.rag.reset_collection()

        self.client.delete_collection.assert_called_once_with(self.rag.COLLECTION_NAME)
        self.client.create_collection.assert_called_once()

    def test_unexpected_delete_failure_is_not_silenced(self):
        self.client.delete_collection.side_effect = RuntimeError("database unavailable")

        with self.assertRaisesRegex(RuntimeError, "database unavailable"):
            self.rag.reset_collection()

        self.client.create_collection.assert_not_called()


if __name__ == "__main__":
    unittest.main()
