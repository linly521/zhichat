"""Offline grounding regressions through the production OA assistant graph."""

from __future__ import annotations

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

# Reuse the disposable settings before importing application modules.
_regressions = (
    sys.modules.get("test_regressions")
    or sys.modules.get("tests.test_regressions")
    or importlib.import_module(f"{__package__}.test_regressions" if __package__ else "test_regressions")
)

from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, HumanMessage, ToolMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from pydantic import Field  # noqa: E402

from ai.agent.oa_assistant import build_agent  # noqa: E402
from ai.rag import grounding  # noqa: E402
from core.config import settings  # noqa: E402


QUESTION = "直系亲属去世，公司给几天带薪丧假？"
INVALID_ANSWER = "3 天。[EmployeeHandbook.pdf，第24页]"
VALID_ANSWER = "五天。[EmployeeHandbook.pdf，第17页]"


class ScriptedGroundingModel(BaseChatModel):
    """Return scripted replies, repeating the last one if rewriting continues."""

    replies: list[str]
    call_count: int = 0
    prompts: list[list[BaseMessage]] = Field(default_factory=list)

    @property
    def _llm_type(self):
        return "offline-grounding-model"

    def bind_tools(self, tools, **kwargs):
        return self

    def _reply(self, messages):
        self.prompts.append(list(messages))
        answer = self.replies[min(self.call_count, len(self.replies) - 1)]
        self.call_count += 1
        return AIMessage(content=answer, id=f"grounding-answer-{self.call_count}")

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=self._reply(messages))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        reply = self._reply(messages)
        yield ChatGenerationChunk(message=AIMessageChunk(content=reply.content, id=reply.id))


class GroundingGraphTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch(
            "socket.getaddrinfo", side_effect=AssertionError("Grounding graph tests must stay offline"),
        ))
        self.enterContext(patch.object(settings, "MEMORY_ENABLED", False))
        self.enterContext(patch.object(settings, "GROUNDING_ENABLED", True))
        self.enterContext(patch.object(settings, "GROUNDING_MAX_RETRY", 1))
        self.enterContext(patch.object(settings, "GROUNDING_MIN_EVIDENCE", 1))
        passage = "直系亲属去世可享受五天带薪丧假。"
        self.documents = [SimpleNamespace(
            text=passage, metadata={"source": "EmployeeHandbook.pdf"}, page=16, id="chunk-16",
        )]
        self.evidence = [grounding.EvidenceItem("EmployeeHandbook.pdf", 17, passage, "chunk-16")]
        self.retrieve = self.enterContext(patch(
            "ai.agent.oa_assistant.aretrieve_handbook",
            new=AsyncMock(return_value=self.documents),
        ))

    async def invoke(self, replies, question=QUESTION):
        self.model = ScriptedGroundingModel(replies=replies, cache=False)
        self.enterContext(patch("ai.agent.oa_assistant.get_model", return_value=self.model))
        graph = build_agent(MemorySaver())
        return await graph.ainvoke(
            {"messages": [HumanMessage(content=question)]},
            {"configurable": {"thread_id": f"grounding:{self._testMethodName}"}},
        )

    def assert_single_answer(self, state):
        answers = [
            message for message in state["messages"]
            if isinstance(message, AIMessage) and not message.tool_calls
        ]
        self.assertEqual(len(answers), 1)
        self.assertEqual(state["messages"][-1].id, "grounding-answer-1")

    async def test_invalid_page_is_corrected_by_one_rewrite(self):
        state = await self.invoke([INVALID_ANSWER, VALID_ANSWER])

        answer = state["messages"][-1].content
        self.assertNotIn("第24页", answer)
        self.assertIn("第17页", answer)
        self.assertEqual(answer, VALID_ANSWER)
        self.assertEqual(self.model.call_count, 2)
        self.retrieve.assert_awaited_once_with(QUESTION)
        self.assert_single_answer(state)

    async def test_failed_rewrite_uses_evidence_only_fallback(self):
        state = await self.invoke([INVALID_ANSWER])

        answer = state["messages"][-1].content
        self.assertEqual(answer, grounding.fallback_answer(self.evidence))
        self.assertNotIn("第24页", answer)
        self.assertEqual(self.model.call_count, 2)
        self.retrieve.assert_awaited_once_with(QUESTION)
        self.assert_single_answer(state)

    async def test_valid_citation_keeps_answer_without_rewriting(self):
        state = await self.invoke([VALID_ANSWER])

        self.assertEqual(state["messages"][-1].content, VALID_ANSWER)
        self.assertEqual(self.model.call_count, 1)
        self.retrieve.assert_awaited_once_with(QUESTION)

    async def test_greeting_does_not_retrieve(self):
        answer = "你好，有什么可以帮你？"
        state = await self.invoke([answer], question="你好")

        self.assertEqual(state["messages"][-1].content, answer)
        self.assertEqual(self.model.call_count, 1)
        self.retrieve.assert_not_awaited()
        self.assertFalse(state["evidence_ready"])

    async def test_empty_retrieval_keeps_not_found_answer_without_rewriting(self):
        self.retrieve.return_value = []
        answer = "手册中没有找到相关内容，可以换个关键词再问。"
        state = await self.invoke([answer])

        self.assertEqual(state["messages"][-1].content, answer)
        self.assertEqual(self.model.call_count, 1)
        self.retrieve.assert_awaited_once_with(QUESTION)
        self.assertEqual(state["evidence"], [])
        self.assertTrue(state["evidence_ready"])

    async def test_disabled_grounding_skips_retrieval_and_verification(self):
        with patch.object(settings, "GROUNDING_ENABLED", False), patch(
            "ai.agent.oa_assistant.grounding.citation_problems", wraps=grounding.citation_problems,
        ) as check_citations:
            state = await self.invoke([INVALID_ANSWER])

        self.assertEqual(state["messages"][-1].content, INVALID_ANSWER)
        self.assertEqual(self.model.call_count, 1)
        self.retrieve.assert_not_awaited()
        check_citations.assert_not_called()
        self.assertFalse(state["evidence_ready"])

    async def test_synthetic_handbook_call_is_followed_by_matching_tool_result(self):
        state = await self.invoke([VALID_ANSWER])

        self.assertEqual(state["messages"][-1].content, VALID_ANSWER)
        calls = [
            (index, message) for index, message in enumerate(state["messages"])
            if isinstance(message, AIMessage) and message.tool_calls
            and message.tool_calls[0]["name"] == "search_handbook"
        ]
        self.assertEqual(len(calls), 1)
        index, message = calls[0]
        call = message.tool_calls[0]
        result = state["messages"][index + 1]
        self.assertIsInstance(result, ToolMessage)
        self.assertEqual(call["args"], {"query": QUESTION})
        self.assertEqual(result.name, "search_handbook")
        self.assertEqual(result.tool_call_id, call["id"])
        self.assertTrue(result.content.startswith("[EmployeeHandbook.pdf，第17页]"))
        self.assertEqual(result.content, grounding.format_passages(self.evidence))
        self.assertEqual(state["evidence"], [{
            "source": "EmployeeHandbook.pdf", "page": 17,
            "text": self.documents[0].text, "chunk_id": "chunk-16",
        }])
        self.assertTrue(state["evidence_ready"])
        self.retrieve.assert_awaited_once_with(QUESTION)
        # The evidence must reach the first model call, before it can select a tool.
        self.assertEqual(self.model.prompts[0][-2:], [message, result])
        self.assertEqual(self.model.call_count, 1)


if __name__ == "__main__":
    unittest.main()
