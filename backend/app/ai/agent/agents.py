"""Agent graphs are constructed on demand using the application's checkpointer."""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

DEFAULT_AGENT = "oa-assistant"
AGENT_DESCRIPTIONS = {
    "general-assistant": "通用助手 · 日常问答、写作与知识整理",
    "math-assistant": "数学助手 · 推导、计算与解题讲解",
    "code-assistant": "编程助手 · 代码编写、调试与技术解释",
    DEFAULT_AGENT: "知识助手 · 制度手册与组织信息问答",
    "multi-agent-supervisor": "协作助手 · 自动协调通用、数学与编程专家",
}


@dataclass
class AgentRegistry:
    checkpointer: BaseCheckpointSaver

    def __post_init__(self):
        self.graphs: dict[str, CompiledStateGraph] = {}
        self.active: dict[str, object] = {}

    def get(self, agent_id: str) -> CompiledStateGraph:
        if agent_id not in AGENT_DESCRIPTIONS:
            raise HTTPException(status_code=404, detail="Unknown agent")
        if agent_id not in self.graphs:
            try:
                if agent_id == DEFAULT_AGENT:
                    from ai.agent.oa_assistant import build_agent
                    graph = build_agent(self.checkpointer)
                elif agent_id == "multi-agent-supervisor":
                    from ai.agent.multi_agent import build_agent
                    graph = build_agent(self.checkpointer)
                else:
                    from ai.agent.simple_assistant import build_agent
                    graph = build_agent(self.checkpointer, agent_id)
                self.graphs[agent_id] = graph
            except (ValueError, KeyError) as exc:
                raise HTTPException(status_code=503, detail="Configure the selected chat model before using this assistant.") from exc
        return self.graphs[agent_id]

    def acquire(self, thread_key: str) -> object:
        if thread_key in self.active:
            raise HTTPException(status_code=409, detail="This conversation is still processing a request.")
        token = object()
        self.active[thread_key] = token
        return token

    def release(self, thread_key: str, token: object):
        if self.active.get(thread_key) is token:
            self.active.pop(thread_key, None)

    @contextmanager
    def reserve(self, thread_key: str):
        token = self.acquire(thread_key)
        try:
            yield
        finally:
            self.release(thread_key, token)
