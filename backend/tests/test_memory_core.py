"""Offline tests for layered memory: storage, summarising, extraction and injection.

Run from backend/: python -m unittest tests.test_memory_core -v
No provider key, network access or real conversation data is used.
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import unittest
from unittest.mock import patch

# Reuse the disposable database and environment prepared by the API regressions.
_regressions = (
    sys.modules.get("test_regressions")
    or sys.modules.get("tests.test_regressions")
    or importlib.import_module(f"{__package__}.test_regressions" if __package__ else "test_regressions")
)

from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from sqlalchemy import text  # noqa: E402

import main  # noqa: E402
from ai.memory import context, extraction, store, summarizer  # noqa: E402
from db.database import async_engine  # noqa: E402


class ScriptedModel(BaseChatModel):
    """Return one prepared text and remember every prompt it received."""

    answer: str = ""

    @property
    def _llm_type(self):
        return "offline-memory-model"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        CALLS.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.answer))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


CALLS: list[list] = []


async def _clear_memory_tables() -> None:
    async with async_engine.begin() as connection:
        await connection.execute(text("DELETE FROM long_term_memory"))
        await connection.execute(text("DELETE FROM conversation_summary"))


def tearDownModule():
    asyncio.run(async_engine.dispose())


class MemoryTestBase(unittest.TestCase):
    def setUp(self):
        CALLS.clear()
        self.client = TestClient(main.app)
        self.client.__enter__()  # the app lifespan creates the memory tables
        self.addCleanup(self.client.__exit__, None, None, None)
        asyncio.run(_clear_memory_tables())

    def remember(self, content, kind="name", key="名字", quote="原文", thread_id="thread-a"):
        return asyncio.run(store.add_memory(
            thread_key=f"oa-assistant:{thread_id}", agent_id="oa-assistant", thread_id=thread_id,
            kind=kind, key=key, content=content, quote=quote,
        ))


class MemoryApiTests(MemoryTestBase):
    def test_memories_are_listed_filtered_and_deleted(self):
        self.remember("张三", thread_id="thread-a")
        self.remember("喜欢简短回答", kind="preference", key="偏好:回答长度", thread_id="thread-b")

        response = self.client.get("/memory")
        self.assertEqual(response.status_code, 200, response.text)
        listed = response.json()
        self.assertEqual({item["content"] for item in listed}, {"张三", "喜欢简短回答"})
        self.assertEqual({item["source_thread_id"] for item in listed}, {"thread-a", "thread-b"})
        for item in listed:
            self.assertEqual(item["status"], "active")
            self.assertTrue(item["created_at"])

        only_b = self.client.get("/memory", params={"thread_id": "thread-b"}).json()
        self.assertEqual([item["content"] for item in only_b], ["喜欢简短回答"])

        memory_id = listed[0]["id"]
        self.assertEqual(self.client.delete(f"/memory/{memory_id}").status_code, 204)
        self.assertEqual(self.client.delete(f"/memory/{memory_id}").status_code, 404)
        self.assertEqual(len(self.client.get("/memory").json()), 1)

    def test_same_key_supersedes_previous_record_without_deleting_it(self):
        first = self.remember("张三")
        second = self.remember("李四")

        active = self.client.get("/memory").json()
        self.assertEqual([item["id"] for item in active], [second["id"]])

        history = self.client.get("/memory", params={"status": "all"}).json()
        self.assertEqual(len(history), 2)
        old = next(item for item in history if item["id"] == first["id"])
        self.assertEqual(old["status"], "superseded")
        self.assertEqual(old["superseded_by"], second["id"])

    def test_identical_content_is_not_written_twice(self):
        first = self.remember("张三")
        again = self.remember("张三")
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(len(self.client.get("/memory", params={"status": "all"}).json()), 1)

    def test_summary_endpoint_upserts_and_reports_absence(self):
        params = {"thread_id": "thread-a", "agent_id": "oa-assistant"}
        self.assertEqual(self.client.get("/memory/summary", params=params).status_code, 404)

        asyncio.run(store.save_summary("oa-assistant:thread-a", "用户目标：查年假。", 6))
        first = self.client.get("/memory/summary", params=params)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["covered_messages"], 6)

        asyncio.run(store.save_summary("oa-assistant:thread-a", "用户目标：查年假；未决：年假天数。", 12))
        second = self.client.get("/memory/summary", params=params).json()
        self.assertEqual(second["covered_messages"], 12)
        self.assertIn("未决", second["summary"])

        self.assertEqual(self.client.delete("/memory/summary", params=params).status_code, 204)
        self.assertEqual(self.client.get("/memory/summary", params=params).status_code, 404)

    def test_invalid_thread_id_is_rejected(self):
        response = self.client.get("/memory", params={"thread_id": "bad id!"})
        self.assertEqual(response.status_code, 422)


class ExtractionTests(unittest.TestCase):
    def test_only_quotes_present_in_the_user_message_are_accepted(self):
        payload = (
            '{"facts": ['
            '{"kind": "name", "key": "名字", "content": "张三", "quote": "我叫张三"},'
            '{"kind": "preference", "key": "偏好:语言", "content": "英语", "quote": "用户喜欢英语"}'
            "]}"
        )
        MODEL = ScriptedModel(answer=payload)
        with patch.object(extraction, "get_model", return_value=MODEL):
            facts = asyncio.run(extraction.aextract_facts("我叫张三，记住", "fake", 3))
        self.assertEqual([fact["content"] for fact in facts], ["张三"])
        self.assertEqual(facts[0]["quote"], "我叫张三")

    def test_temporary_information_is_not_considered_stable(self):
        self.assertFalse(extraction.should_consider("我今天下午请假"))
        self.assertTrue(extraction.should_consider("记住我的工号是 A001"))
        self.assertTrue(extraction.should_consider("我的邮箱是 zhang@example.test"))

        MODEL = ScriptedModel(answer='{"facts": []}')
        with patch.object(extraction, "get_model", return_value=MODEL):
            self.assertEqual(asyncio.run(extraction.aextract_facts("我今天下午请假", "fake", 3)), [])

    def test_broken_json_and_network_errors_yield_no_facts(self):
        for answer in ('not json', '{"facts": "nope"}', '{"facts": [{"kind": "name"}]}'):
            MODEL = ScriptedModel(answer=answer)
            with patch.object(extraction, "get_model", return_value=MODEL):
                self.assertEqual(asyncio.run(extraction.aextract_facts("我叫张三", "fake", 3)), [])
        with patch.object(extraction, "get_model", side_effect=RuntimeError("provider down")):
            self.assertEqual(asyncio.run(extraction.aextract_facts("我叫张三", "fake", 3)), [])

    def test_fact_count_is_capped(self):
        MODEL = ScriptedModel(answer='{"facts": [' + ",".join(
            f'{{"kind": "fact", "key": "事实{i}", "content": "内容{i}", "quote": "原文"}}' for i in range(5)
        ) + "]}")
        with patch.object(extraction, "get_model", return_value=MODEL):
            facts = asyncio.run(extraction.aextract_facts("原文 原文 原文", "fake", 2))
        self.assertEqual(len(facts), 2)

    def test_explicit_remember_falls_back_to_the_users_own_sentence(self):
        fact = extraction.fallback_fact("  记住：我的工号是 A001  ")
        self.assertEqual(fact["kind"], "note")
        self.assertEqual(fact["content"], "记住：我的工号是 A001")
        self.assertEqual(fact["quote"], fact["content"])


class SummaryTests(unittest.TestCase):
    def test_previous_summary_is_merged_and_empty_reply_raises(self):
        MODEL = ScriptedModel(answer="用户目标：查年假\n已确认事实：无\n未决问题：天数")
        with patch.object(summarizer, "get_model", return_value=MODEL):
            summary = asyncio.run(summarizer.asummarize(
                [HumanMessage(content="年假几天？"), AIMessage(content="正在查")],
                "用户目标：了解假期制度", "fake",
            ))
        self.assertIn("年假", summary)
        sent = "\n".join(str(message.content) for message in CALLS[0])
        self.assertIn("了解假期制度", sent)
        self.assertIn("用户：年假几天？", sent)

        MODEL = ScriptedModel(answer="   ")
        with patch.object(summarizer, "get_model", return_value=MODEL):
            with self.assertRaises(RuntimeError):
                asyncio.run(summarizer.asummarize([HumanMessage(content="hi")], None, "fake"))

    def test_estimate_chars_counts_tool_results(self):
        from langchain_core.messages import ToolMessage

        messages = [HumanMessage(content="abc"), ToolMessage(content="12345", tool_call_id="1")]
        self.assertEqual(summarizer.estimate_chars(messages), 8)


class MemoryBlockTests(unittest.TestCase):
    def test_empty_input_produces_no_block(self):
        self.assertEqual(context.build_memory_block(None, [], 1500), "")
        self.assertEqual(context.build_memory_block({"summary": ""}, [], 1500), "")

    def test_summary_survives_budget_and_memories_are_trimmed(self):
        summary = {"summary": "用户目标：查年假；未决问题：天数"}
        memories = [
            {"key": f"事实{i}", "content": "很长的记忆内容" * 6, "created_at": f"2027-01-0{i}T09:00:00"}
            for i in range(1, 6)
        ]
        block = context.build_memory_block(summary, memories, 220)
        self.assertLessEqual(len(block), 220)
        self.assertIn("用户目标：查年假", block)
        self.assertLess(block.count("- "), len(memories))

    def test_block_orders_memories_newest_first(self):
        memories = [
            {"key": "名字", "content": "张三", "created_at": "2027-01-01T09:00:00"},
            {"key": "工号", "content": "A001", "created_at": "2027-01-02T09:00:00"},
        ]
        block = context.build_memory_block(None, memories, 1500)
        self.assertLess(block.index("工号"), block.index("名字"))
        self.assertIn(context.MEMORY_HEADER, block)


if __name__ == "__main__":
    unittest.main()

