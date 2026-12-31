from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from ai.agent.agents import DEFAULT_AGENT

AgentId = Literal["general-assistant", "math-assistant", "code-assistant", "oa-assistant", "multi-agent-supervisor"]


class UserInput(BaseModel):
    message: str = Field(min_length=1, max_length=50000)
    thread_id: str | None = Field(default=None, min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$")
    agent_id: AgentId = DEFAULT_AGENT
    agent_config: dict[str, Any] = Field(default_factory=dict)
    regenerate: bool = False

    @field_validator("message")
    @classmethod
    def nonblank_message(cls, value: str):
        if not value.strip():
            raise ValueError("Message cannot be blank")
        return value

    @field_validator("agent_config")
    @classmethod
    def validate_config(cls, value: dict):
        reserved = {"thread_id", "model", "checkpoint_id", "checkpoint_ns", "checkpoint_map"}
        if any(k in reserved or k.startswith("__") for k in value):
            raise ValueError("agent_config contains a reserved key")
        return value


class StreamInput(UserInput):
    stream_tokens: bool = True


class ChatMessage(BaseModel):
    type: Literal["human", "ai", "tool", "custom"]
    content: str
    id: str | None = None
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    tool_call_id: str | None = None
    run_id: str | None = None
    thread_id: str | None = None
    response_metadata: dict[str, Any] = Field(default_factory=dict)
    custom_data: dict[str, Any] = Field(default_factory=dict)
