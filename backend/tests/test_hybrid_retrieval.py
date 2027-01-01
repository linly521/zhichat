"""Deterministic hybrid retrieval tests without provider or Chroma I/O."""

import asyncio
from contextlib import ExitStack
import importlib
from pathlib import Path
import sys
from threading import get_ident
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4


BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND / "app") not in sys.path:
    sys.path.insert(0, str(BACKEND / "app"))


class FakeCollection:
    def __init__(self, records, vector_ids):
        self.id = str(uuid4())
        self.name = "handbook"
        self.records = records
        self.vector_ids = vector_ids
        self.get_calls = 0
        self.query_calls = []
        self.thread_ids = []

    def count(self):
        self.thread_ids.append(get_ident())
        return len(self.records)

    def get(self, offset=0, limit=None, include=None):
        self.get_calls += 1
        records = self.records[offset:None if limit is None else offset + limit]
        return {
            "ids": [item["id"] for item in records],
            "documents": [item["text"] for item in records],
            "metadatas": [item["metadata"] for item in records],
        }

    def query(self, **kwargs):
        self.thread_ids.append(get_ident())
        self.query_calls.append(kwargs)
        by_id = {item["id"]: item for item in self.records}
        records = [by_id[key] for key in self.vector_ids[:kwargs["n_results"]]]
        return {
            "ids": [[item["id"] for item in records]],
            "documents": [[item["text"] for item in records]],
            "metadatas": [[item["metadata"] for item in records]],
            "embeddings": [[item["embedding"] for item in records]],
        }


class FakeEmbeddings:
    def __init__(self, records, query_vector=None):
        self.records = records
        self.query_vector = query_vector or [5.0, 0.0]
        self.query_calls = []
        self.document_calls = []

    def embed_query(self, query):
        self.query_calls.append(query)
        return self.query_vector

    def embed_documents(self, texts):
        self.document_calls.append(list(texts))
        by_text = {item["text"]: item["embedding"] for item in self.records}
        return [by_text[text] for text in texts]


def record(identifier, text, vector=None, page=0):
    return {
        "id": identifier,
        "text": text,
        "metadata": {"source": "EmployeeHandbook.pdf", "page": page},
        "embedding": vector if vector is not None else [1.0, 0.0],
    }


def fillers():
    return [record(f"filler-{index}", f"ordinary unrelated policy {index}") for index in range(5)]


class HybridRetrievalTests(unittest.TestCase):
    def setUp(self):
        # Delay settings imports until discovery has loaded regression environments.
        self.hybrid = importlib.import_module("ai.rag.hybrid_retrieval")
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        for key, value in {
            "RETRIEVAL_VECTOR_K": 10,
            "RETRIEVAL_BM25_K": 10,
            "RETRIEVAL_FINAL_K": 4,
            "RETRIEVAL_MIN_SIMILARITY": 0.35,
            "RETRIEVAL_CONTEXT_NEIGHBORS": 0,
            "RERANK_ENABLED": False,
            "RERANK_MODEL": "gte-rerank-v2",
            "RERANK_TIMEOUT_SECONDS": 15.0,
            "DASHSCOPE_API_KEY": "offline-test-key",
        }.items():
            self.resources.enter_context(patch.object(self.hybrid.settings, key, value))
        self.resources.enter_context(patch(
            "socket.getaddrinfo", side_effect=AssertionError("Hybrid tests must stay offline"),
        ))
        self.http_post = self.resources.enter_context(patch.object(
            self.hybrid.httpx, "post", side_effect=AssertionError("Unexpected rerank request"),
        ))

    def configure(self, records, vector_ids, query_vector=None):
        collection = FakeCollection(records, vector_ids)
        embeddings = FakeEmbeddings(records, query_vector)
        self.get_collection = self.resources.enter_context(patch.object(
            self.hybrid.rag, "get_collection", return_value=(None, collection),
        ))
        self.get_embeddings = self.resources.enter_context(patch.object(
            self.hybrid.rag, "get_embeddings", return_value=embeddings,
        ))
        return collection, embeddings

    def enable_rerank(self):
        self.resources.enter_context(patch.object(self.hybrid.settings, "RERANK_ENABLED", True))

    def test_bm25_rare_word_recalls_a_chunk_missing_from_vector_results(self):
        rare = record("rare", "quasarlex special election benefit", [4.0, 3.0], page=15)
        self.configure([rare, *fillers()], ["filler-0"])

        results = self.hybrid.retrieve_handbook("quasarlex")

        by_id = {item.id: item for item in results}
        self.assertIn("rare", by_id)
        self.assertGreater(by_id["rare"].bm25_score, 0)
        self.assertEqual(by_id["rare"].text, rare["text"])
        self.assertEqual(by_id["rare"].page, 15)
        self.http_post.assert_not_called()

    def test_duplicate_hits_are_merged_and_preserve_both_scores(self):
        rare = record("shared", "quasarlex special benefit", [2.0, 0.0])
        _, embeddings = self.configure([rare, *fillers()], ["shared"])

        results = self.hybrid.retrieve_handbook("quasarlex")

        self.assertEqual([item.id for item in results], ["shared"])
        self.assertAlmostEqual(results[0].vector_score, 1.0)
        self.assertGreater(results[0].bm25_score, 0)
        self.assertIsNone(results[0].rerank_score)
        self.assertEqual(embeddings.document_calls, [])

    def test_all_candidates_below_cosine_threshold_return_empty(self):
        records = [record("orthogonal", "ordinary policy", [0.0, 4.0]),
                   record("opposite", "other rules", [-2.0, 0.0])]
        self.configure(records, ["orthogonal", "opposite"])
        self.enable_rerank()

        self.assertEqual(self.hybrid.retrieve_handbook("unknown"), [])

        self.http_post.assert_not_called()

    def test_rerank_network_failure_falls_back_to_rrf_order(self):
        records = [record("vector-first", "standard leave policy"),
                   record("shared", "quasarlex special benefit", [4.0, 3.0]), *fillers()]
        self.configure(records, ["vector-first", "shared"])
        self.enable_rerank()
        self.http_post.side_effect = self.hybrid.httpx.ConnectError("Synthetic offline failure")

        with self.assertLogs(self.hybrid.__name__, level="WARNING"):
            results = self.hybrid.retrieve_handbook("quasarlex", final_k=1)

        # A rank-two vector hit plus rank-one lexical hit beats a single rank-one hit.
        self.assertEqual([item.id for item in results], ["shared"])
        self.assertIsNone(results[0].rerank_score)
        self.http_post.assert_called_once()

    def test_bm25_only_candidates_are_batch_embedded_and_filtered_by_cosine(self):
        allowed = record("lexical-allowed", "quasarlex exceptional paid leave", [4.0, 3.0])
        rejected = record("lexical-rejected", "quasarlex unrelated allocation", [1.0, 10.0])
        records = [allowed, rejected, *fillers()]
        _, embeddings = self.configure(records, ["filler-0"])

        results = self.hybrid.retrieve_handbook("quasarlex")

        identifiers = [item.id for item in results]
        self.assertIn("lexical-allowed", identifiers)
        self.assertNotIn("lexical-rejected", identifiers)
        self.assertEqual(len(embeddings.document_calls), 1)
        self.assertCountEqual(embeddings.document_calls[0], [allowed["text"], rejected["text"]])

    def test_cosine_is_normalized_and_query_includes_stored_embeddings(self):
        records = [record("scaled", "standard policy", [3.0, 4.0])]
        collection, _ = self.configure(records, ["scaled"], query_vector=[10.0, 0.0])

        results = self.hybrid.retrieve_handbook("unknown")

        self.assertAlmostEqual(results[0].vector_score, 0.6)
        self.assertEqual(collection.query_calls[0]["query_embeddings"], [[10.0, 0.0]])
        self.assertCountEqual(collection.query_calls[0]["include"], ["documents", "metadatas", "embeddings"])
        self.assertLessEqual(collection.query_calls[0]["n_results"], len(records))

    def test_numpy_chroma_embeddings_are_scored_and_ranked_by_cosine(self):
        import numpy as np

        records = [record("lower", "ordinary policy", [3.0, 4.0]),
                   record("higher", "another policy", [4.0, 3.0])]
        collection, _ = self.configure(records, ["lower", "higher"])
        original_query = collection.query

        def query_with_numpy_embeddings(**kwargs):
            result = original_query(**kwargs)
            result["embeddings"] = np.asarray(result["embeddings"], dtype=np.float32)
            return result

        with patch.object(collection, "query", side_effect=query_with_numpy_embeddings):
            results = self.hybrid.retrieve_handbook("unknown")

        self.assertEqual([item.id for item in results], ["higher", "lower"])
        self.assertAlmostEqual(results[0].vector_score, 0.8)
        self.assertAlmostEqual(results[1].vector_score, 0.6)

    def test_diagnostics_keep_prefilter_maximum_including_bm25_only_candidates(self):
        records = [record("vector", "ordinary policy", [3.0, 4.0]),
                   record("lexical", "quasarlex exceptional benefit", [4.0, 3.0]), *fillers()]
        self.configure(records, ["vector"])

        with patch.object(self.hybrid.settings, "RETRIEVAL_MIN_SIMILARITY", 0.9):
            with self.hybrid.capture_retrieval_diagnostics() as diagnostics:
                self.assertEqual(self.hybrid.retrieve_handbook("quasarlex"), [])
                self.assertAlmostEqual(diagnostics["max_candidate_similarity"], 0.8)
                # The second call has no lexical hit and replaces the previous maximum.
                self.assertEqual(self.hybrid.retrieve_handbook("unknown"), [])
                self.assertAlmostEqual(diagnostics["max_candidate_similarity"], 0.6)

        self.http_post.assert_not_called()

    def test_rerank_success_uses_response_indices_scores_and_explicit_limit(self):
        records = [record("first", "first policy"), record("second", "second policy", [4.0, 3.0], page=9)]
        self.configure(records, ["first", "second"])
        self.enable_rerank()
        self.http_post.side_effect = None
        response = Mock(status_code=200)
        response.json.return_value = {"output": {"results": [{"index": 1, "relevance_score": 0.98}]}}
        self.http_post.return_value = response

        results = self.hybrid.retrieve_handbook("unknown", final_k=1)

        self.assertEqual([item.id for item in results], ["second"])
        self.assertEqual(results[0].rerank_score, 0.98)
        self.assertEqual(results[0].page, 9)
        args, kwargs = self.http_post.call_args
        self.assertEqual(args[0], "https://dashscope.aliyuncs.com/api/v1/services/rerank/text-rerank/text-rerank")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer offline-test-key")
        self.assertEqual(kwargs["timeout"], 15.0)
        self.assertEqual(kwargs["json"], {
            "model": "gte-rerank-v2",
            "input": {"query": "unknown", "documents": [item["text"] for item in records]},
            "parameters": {"return_documents": False, "top_n": 1},
        })

    def test_rerank_non_200_and_invalid_payload_fall_back_without_raising(self):
        self.configure([record("first", "first policy"), record("second", "second policy")], ["first", "second"])
        self.enable_rerank()
        self.http_post.side_effect = None
        for response in (Mock(status_code=503), Mock(status_code=200)):
            with self.subTest(status=response.status_code):
                response.json.return_value = {"output": {"results": [{"index": 99}]}}
                self.http_post.return_value = response
                with self.assertLogs(self.hybrid.__name__, level="WARNING"):
                    results = self.hybrid.retrieve_handbook("unknown", final_k=1)
                self.assertEqual([item.id for item in results], ["first"])
                self.assertIsNone(results[0].rerank_score)

    def test_missing_rerank_key_falls_back_without_http_request(self):
        self.configure([record("first", "first policy")], ["first"])
        self.enable_rerank()
        with patch.object(self.hybrid.settings, "DASHSCOPE_API_KEY", None):
            with self.assertLogs(self.hybrid.__name__, level="WARNING"):
                results = self.hybrid.retrieve_handbook("unknown")

        self.assertEqual([item.id for item in results], ["first"])
        self.http_post.assert_not_called()

    def test_bm25_cache_is_reused_and_rebuilt_when_collection_count_changes(self):
        records = [record("rare", "quasarlex special policy"), *fillers()]
        collection, _ = self.configure(records, ["filler-0"])
        self.hybrid.retrieve_handbook("quasarlex")
        original_reads = collection.get_calls

        self.hybrid.retrieve_handbook("quasarlex")
        self.assertEqual(collection.get_calls, original_reads)

        records.append(record("new-upload", "newtoken uploaded policy", [4.0, 3.0]))
        results = self.hybrid.retrieve_handbook("newtoken")
        self.assertGreater(collection.get_calls, original_reads)
        self.assertIn("new-upload", [item.id for item in results])

    def test_empty_query_does_not_construct_collection_or_embeddings(self):
        self.configure([], [])

        self.assertEqual(self.hybrid.retrieve_handbook("  \n"), [])

        self.get_collection.assert_not_called()
        self.get_embeddings.assert_not_called()
        self.http_post.assert_not_called()

    def test_context_neighbors_stitch_same_page_chunks_and_stop_at_page_edges(self):
        previous = record("previous", "before the answer sentence", [2.0, 0.0], page=8)
        picked = record("picked", "the answer sentence begins here", [4.0, 3.0], page=9)
        following = record("following", "and ends on this chunk", [2.0, 0.0], page=9)
        elsewhere = record("elsewhere", "unrelated next page text", [2.0, 0.0], page=10)
        self.configure([previous, picked, following, elsewhere], ["picked"])
        self.resources.enter_context(patch.object(self.hybrid.settings, "RETRIEVAL_CONTEXT_NEIGHBORS", 1))

        results = self.hybrid.retrieve_handbook("unknown")

        self.assertEqual([item.id for item in results], ["picked"])
        self.assertEqual(results[0].page, 9)
        self.assertEqual(results[0].text, "the answer sentence begins here and ends on this chunk")
        self.assertAlmostEqual(results[0].vector_score, 0.8)

    def test_context_neighbors_zero_keeps_the_original_passage(self):
        picked = record("picked", "the answer sentence begins here", [4.0, 3.0], page=9)
        following = record("following", "and ends on this chunk", [2.0, 0.0], page=9)
        self.configure([picked, following], ["picked"])

        results = self.hybrid.retrieve_handbook("unknown")

        self.assertEqual(results[0].text, "the answer sentence begins here")

    def test_overlapping_stitches_collapse_to_one_passage(self):
        first = record("first", "employees earn three weeks of vacation in the third year", [4.0, 3.0], page=14)
        second = record("second", "three weeks of vacation in the third year of employment", [4.0, 3.0], page=14)
        self.configure([first, second], ["first", "second"])
        self.resources.enter_context(patch.object(self.hybrid.settings, "RETRIEVAL_CONTEXT_NEIGHBORS", 1))

        results = self.hybrid.retrieve_handbook("unknown")

        self.assertEqual(len(results), 1)
        self.assertIn("three weeks of vacation", results[0].text)

    def test_async_wrapper_runs_blocking_collection_calls_on_a_worker_thread(self):
        collection, _ = self.configure([record("first", "ordinary policy")], ["first"])
        event_loop_thread = get_ident()

        results = asyncio.run(self.hybrid.aretrieve_handbook("unknown", final_k=1))

        self.assertEqual([item.id for item in results], ["first"])
        self.assertTrue(collection.thread_ids)
        self.assertTrue(all(identifier != event_loop_thread for identifier in collection.thread_ids))


if __name__ == "__main__":
    unittest.main()
