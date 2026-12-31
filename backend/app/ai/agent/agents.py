"""Agent graphs are constructed on demand using the application's checkpointer."""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from fastapi import HTTPException
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph

DEFAULT_AGENT = "oa-assistant"
AGENT_DESCRIPTIONS = {
    DEFAULT_AGENT: "OA assistant with employee, department, and handbook tools",
    "multi-agent-supervisor": "Supervisor with mathematics, programming, and general assistants",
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
            if agent_id == DEFAULT_AGENT:
                from ai.agent.oa_assistant import build_agent
            else:
                from ai.agent.multi_agent import build_agent
            try:
                self.graphs[agent_id] = build_agent(self.checkpointer)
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
