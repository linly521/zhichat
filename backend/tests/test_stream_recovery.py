"""Offline regressions for cancelled ToolNodes and safe next-turn preparation.

Run from backend/: python -m unittest tests.test_stream_recovery -v
"""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

# Install the existing disposable environment before importing application code.
# Importing this module alone must never open the developer's actual databases.
_test_environment = (
    sys.modules.get("test_regressions")
    or sys.modules.get("tests.test_regressions")
    or importlib.import_module("tests.test_regressions")
)

from fastapi import HTTPException
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command, interrupt
from starlette.requests import Request

from ai.agent.agents import AgentRegistry
from api.chat_routes import (
    CHAT_FAILURE, RECOVERABLE_TOOLS, has_interrupt, invoke, prepare, stream, thread_key,
)
from api.schema.chatSchema import StreamInput


class ToolRecoveryRegressions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        network_guard = patch("socket.getaddrinfo", side_effect=AssertionError("Recovery tests must stay offline"))
        network_guard.start()
        self.addCleanup(network_guard.stop)
        self.registry = AgentRegistry(checkpointer=MemorySaver())
        self.user = StreamInput(message="new input", thread_id="recovery")
        self.key = thread_key(self.user.agent_id, self.user.thread_id)
        self.config = {"configurable": {"thread_id": self.key}}
        self.request = Request({
            "type": "http",
            "app": SimpleNamespace(state=SimpleNamespace(agents=self.registry)),
        })
        self.tool_started = asyncio.Event()
        self.model_started = asyncio.Event()
        self.allow_tool = asyncio.Event()
        self.allow_model = asyncio.Event()
        self.tool_attempts = []
        self.approvals = []

    def build_graph(self, *, tool_name="get_user_info", pause=None, approval=False, later_interrupt=False):
        async def lookup():
            """Return deterministic synthetic data without any external resources."""
            self.tool_attempts.append(tool_name)
            if pause == "tool" and not self.allow_tool.is_set():
                self.tool_started.set()
                await self.allow_tool.wait()
            if approval:
                self.approvals.append(interrupt("Approve this pending action?"))
            return "synthetic tool result"

        lookup_tool = tool(tool_name)(lookup)

        async def model(state):
            last = state["messages"][-1]
            if isinstance(last, HumanMessage) and last.content == "original":
                return {"messages": [AIMessage(content="", tool_calls=[{
                    "name": tool_name, "args": {}, "id": "lookup-1", "type": "tool_call",
                }])]}
            if isinstance(last, ToolMessage):
                if pause == "model" and not self.allow_model.is_set():
                    self.model_started.set()
                    await self.allow_model.wait()
                if later_interrupt:
                    self.approvals.append(interrupt("Confirm the recovered result?"))
                return {"messages": [AIMessage(content="previous complete")]}
            return {"messages": [AIMessage(content="new complete")]}

        graph = StateGraph(MessagesState)
        graph.add_node("model", model)
        graph.add_node("tools", ToolNode([lookup_tool]))
        graph.set_entry_point("model")
        graph.add_edge("tools", "model")
        graph.add_conditional_edges(
            "model", lambda state: "tools" if state["messages"][-1].tool_calls else "done",
            {"tools": "tools", "done": END},
        )
        compiled = graph.compile(checkpointer=self.registry.checkpointer)
        self.registry.graphs[self.user.agent_id] = compiled
        return compiled

    async def cancel_stream_at(self, started):
        original = self.user.model_copy(update={"message": "original"})
        response = await stream(original, self.request)
        generator = response.body_iterator
        self.assertIn('"metadata"', await anext(generator))

        async def consume():
            return [item async for item in generator]

        task = asyncio.create_task(consume())
        try:
            await asyncio.wait_for(started.wait(), timeout=3)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertNotIn(self.key, self.registry.active)

    async def messages(self, graph):
        return (await graph.aget_state(self.config)).values["messages"]

    async def test_cancelled_real_toolnode_recovers_before_next_stream_submits_user_input(self):
        graph = self.build_graph(pause="tool")
        await self.cancel_stream_at(self.tool_started)
        cancelled = await graph.aget_state(self.config)
        self.assertEqual(cancelled.next, ("tools",))
        self.assertFalse(has_interrupt(cancelled))
        self.assertEqual([type(item) for item in cancelled.values["messages"]], [HumanMessage, AIMessage])

        self.allow_tool.set()
        response = await stream(self.user, self.request)
        # Preparation finishes the old turn before the new response can start.
        restored = await self.messages(graph)
        self.assertEqual([type(item) for item in restored], [HumanMessage, AIMessage, ToolMessage, AIMessage])
        self.assertEqual(restored[-1].content, "previous complete")
        self.assertEqual(self.tool_attempts, ["get_user_info", "get_user_info"])
        frames = [json.loads(item[len("data: "):]) async for item in response.body_iterator]
        self.assertEqual(frames[-1]["type"], "end")
        self.assertNotIn("error", [frame["type"] for frame in frames])
        final = await self.messages(graph)
        self.assertEqual([type(item) for item in final], [
            HumanMessage, AIMessage, ToolMessage, AIMessage, HumanMessage, AIMessage,
        ])
        self.assertEqual(final[-2].content, "new input")
        self.assertEqual(sum(isinstance(item, ToolMessage) for item in final), 1)
        self.assertNotIn(self.key, self.registry.active)

    async def test_regenerate_removes_the_whole_previous_tool_trace_before_running_again(self):
        graph = self.build_graph()
        original = self.user.model_copy(update={"message": "original"})
        self.assertEqual((await invoke(original, self.request)).content, "previous complete")
        previous = await self.messages(graph)
        retry = original.model_copy(update={"message": "ignored retry label", "regenerate": True})
        self.assertEqual((await invoke(retry, self.request)).content, "previous complete")
        regenerated = await self.messages(graph)
        self.assertEqual([type(item) for item in regenerated], [HumanMessage, AIMessage, ToolMessage, AIMessage])
        self.assertEqual(regenerated[0].id, previous[0].id)
        self.assertEqual(regenerated[0].content, "original")
        self.assertTrue(set(item.id for item in previous[1:]).isdisjoint(item.id for item in regenerated[1:]))
        self.assertEqual(self.tool_attempts, ["get_user_info", "get_user_info"])
        self.assertNotIn(self.key, self.registry.active)

    async def test_regenerate_rejects_unfinished_tool_work_without_recovery_or_mutation(self):
        graph = self.build_graph(pause="tool")
        await self.cancel_stream_at(self.tool_started)
        before = await self.messages(graph)
        retry = self.user.model_copy(update={"regenerate": True})
        for endpoint in (invoke, stream):
            with self.subTest(endpoint=endpoint.__name__):
                with self.assertRaises(HTTPException) as raised:
                    await endpoint(retry, self.request)
                self.assertEqual(raised.exception.status_code, 409)
                self.assertEqual(await self.messages(graph), before)
                self.assertEqual(self.tool_attempts, ["get_user_info"])
                self.assertNotIn(self.key, self.registry.active)

    async def test_regenerate_cannot_answer_a_pending_human_approval(self):
        graph = self.build_graph(tool_name="approved_action", approval=True)
        await graph.ainvoke({"messages": [HumanMessage(content="original")]}, self.config)
        before = await self.messages(graph)
        retry = self.user.model_copy(update={"message": "approved", "regenerate": True})
        with self.assertRaises(HTTPException) as raised:
            await invoke(retry, self.request)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertEqual(await self.messages(graph), before)
        self.assertEqual(self.approvals, [])
        self.assertTrue(has_interrupt(await graph.aget_state(self.config)))

    async def test_committed_tool_result_is_not_executed_again_when_cancelled_model_recovers(self):
        graph = self.build_graph(pause="model")
        await self.cancel_stream_at(self.model_started)
        cancelled = await graph.aget_state(self.config)
        self.assertEqual(cancelled.next, ("model",))
        self.assertIsInstance(cancelled.values["messages"][-1], ToolMessage)
        self.allow_model.set()
        result = await invoke(self.user, self.request)
        self.assertEqual(result.content, "new complete")
        self.assertEqual(self.tool_attempts, ["get_user_info"])
        self.assertEqual([item.content for item in await self.messages(graph) if isinstance(item, AIMessage)], [
            "", "previous complete", "new complete",
        ])
        self.assertNotIn(self.key, self.registry.active)

    async def test_unknown_pending_tool_is_blocked_without_replay_or_new_human_message(self):
        self.assertEqual(RECOVERABLE_TOOLS, {"get_user_info", "get_user_department", "search_handbook"})
        graph = self.build_graph(tool_name="delete_employee", pause="tool")
        await self.cancel_stream_at(self.tool_started)
        before = await self.messages(graph)
        self.allow_tool.set()
        for endpoint in (invoke, stream):
            with self.subTest(endpoint=endpoint.__name__):
                with self.assertRaises(HTTPException) as raised:
                    await endpoint(self.user, self.request)
                self.assertEqual(raised.exception.status_code, 409)
                self.assertIn("新建一个会话", raised.exception.detail)
                self.assertIn("未提交", raised.exception.detail)
                self.assertEqual(self.tool_attempts, ["delete_employee"])
                self.assertEqual(await self.messages(graph), before)
                self.assertNotIn(self.key, self.registry.active)

    async def test_human_interrupt_keeps_command_resume_even_for_tool_requiring_approval(self):
        graph = self.build_graph(tool_name="approved_action", approval=True)
        original = await graph.ainvoke({"messages": [HumanMessage(content="original")]}, self.config)
        self.assertTrue(original["__interrupt__"])
        self.assertTrue(has_interrupt(await graph.aget_state(self.config)))
        approved = self.user.model_copy(update={"message": "approved"})
        _, kwargs = await prepare(approved, self.registry)
        self.assertIsInstance(kwargs["input"], Command)
        self.assertEqual(kwargs["input"].resume, "approved")
        result = await invoke(approved, self.request)
        self.assertEqual(result.content, "previous complete")
        self.assertEqual(self.approvals, ["approved"])
        self.assertEqual([item.content for item in await self.messages(graph) if isinstance(item, HumanMessage)], ["original"])
        self.assertNotIn(self.key, self.registry.active)

    async def test_recovery_that_creates_interrupt_returns_409_without_submitting_new_input(self):
        graph = self.build_graph(pause="tool", later_interrupt=True)
        await self.cancel_stream_at(self.tool_started)
        self.allow_tool.set()
        with self.assertRaises(HTTPException) as raised:
            await stream(self.user, self.request)
        self.assertEqual(raised.exception.status_code, 409)
        self.assertIn("未提交", raised.exception.detail)
        self.assertTrue(has_interrupt(await graph.aget_state(self.config)))
        self.assertEqual([item.content for item in await self.messages(graph) if isinstance(item, HumanMessage)], ["original"])
        self.assertNotIn(self.key, self.registry.active)
        approved = self.user.model_copy(update={"message": "confirmed"})
        result = await invoke(approved, self.request)
        self.assertEqual(result.content, "previous complete")
        self.assertEqual(self.approvals, ["confirmed"])
        self.assertEqual(self.tool_attempts, ["get_user_info", "get_user_info"])

    async def test_old_corrupted_histories_are_rejected_without_reconstruction(self):
        call = AIMessage(content="", tool_calls=[{
            "name": "get_user_info", "args": {}, "id": "old-call", "type": "tool_call",
        }])
        histories = [
            [HumanMessage(content="old"), call, HumanMessage(content="already inserted")],
            [HumanMessage(content="old"), call, HumanMessage(content="already inserted"),
             ToolMessage(content="late result", tool_call_id="old-call")],
            [HumanMessage(content="old"), ToolMessage(content="orphan result", tool_call_id="missing")],
        ]
        for history in histories:
            for endpoint in (invoke, stream):
                with self.subTest(history=len(history), endpoint=endpoint.__name__):
                    graph = Mock()
                    graph.aget_state = AsyncMock(return_value=SimpleNamespace(
                        values={"messages": history}, next=("tools",), tasks=[],
                    ))
                    graph.ainvoke = AsyncMock()
                    self.registry.graphs[self.user.agent_id] = graph
                    with self.assertRaises(HTTPException) as raised:
                        await endpoint(self.user, self.request)
                    self.assertEqual(raised.exception.status_code, 409)
                    self.assertIn("未提交", raised.exception.detail)
                    graph.ainvoke.assert_not_awaited()
                    self.assertNotIn(self.key, self.registry.active)

    async def test_unfinished_tool_without_a_resumable_checkpoint_is_rejected(self):
        graph = Mock()
        graph.aget_state = AsyncMock(return_value=SimpleNamespace(values={"messages": [
            HumanMessage(content="old"), AIMessage(content="", tool_calls=[{
                "name": "get_user_info", "args": {}, "id": "old-call", "type": "tool_call",
            }]),
        ]}, next=(), tasks=[]))
        graph.ainvoke = AsyncMock()
        self.registry.graphs[self.user.agent_id] = graph
        with self.assertRaises(HTTPException) as raised:
            await stream(self.user, self.request)
        self.assertEqual(raised.exception.status_code, 409)
        graph.ainvoke.assert_not_awaited()
        self.assertNotIn(self.key, self.registry.active)

    async def test_preparation_failures_are_safe_and_release_both_endpoint_reservations(self):
        pending_state = SimpleNamespace(values={"messages": [
            HumanMessage(content="old"), AIMessage(content="", tool_calls=[{
                "name": "get_user_info", "args": {}, "id": "old-call", "type": "tool_call",
            }]),
        ]}, next=("tools",), tasks=[])
        for failure_at in ("construction", "checkpoint", "recovery"):
            for endpoint in (invoke, stream):
                with self.subTest(failure_at=failure_at, endpoint=endpoint.__name__):
                    graph = Mock()
                    graph.aget_state = AsyncMock(return_value=pending_state)
                    graph.ainvoke = AsyncMock(side_effect=RuntimeError("private provider detail"))
                    if failure_at == "checkpoint":
                        graph.aget_state.side_effect = RuntimeError("private checkpoint detail")
                    self.registry.graphs[self.user.agent_id] = graph
                    get = Mock(return_value=graph)
                    if failure_at == "construction":
                        get.side_effect = RuntimeError("private construction detail")
                    with patch.object(self.registry, "get", get):
                        with self.assertRaises(HTTPException) as raised:
                            await endpoint(self.user, self.request)
                    self.assertEqual(raised.exception.status_code, 503)
                    self.assertEqual(raised.exception.detail, CHAT_FAILURE)
                    self.assertNotIn(self.key, self.registry.active)

    async def test_preparation_preserves_http_errors_and_propagates_cancellation(self):
        for failure in (HTTPException(status_code=409, detail="Synthetic conflict"), asyncio.CancelledError()):
            for endpoint in (invoke, stream):
                with self.subTest(failure=type(failure).__name__, endpoint=endpoint.__name__):
                    graph = Mock()
                    graph.aget_state = AsyncMock(side_effect=failure)
                    self.registry.graphs[self.user.agent_id] = graph
                    with self.assertRaises(type(failure)) as raised:
                        await endpoint(self.user, self.request)
                    self.assertIs(raised.exception, failure)
                    self.assertNotIn(self.key, self.registry.active)


if __name__ == "__main__":
    unittest.main()
