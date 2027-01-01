import asyncio
from collections.abc import AsyncGenerator
import json
import logging
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, RemoveMessage, ToolMessage
from langgraph.graph import START
from langgraph.types import Command

from ai.agent.agents import AGENT_DESCRIPTIONS, AgentRegistry
from ai.memory import store
from api.schema.chatSchema import AgentId, ChatMessage, StreamInput, UserInput
from core.config import settings
from utils.chat_utils import convert_message_content_to_string, langchain_to_chat_message, remove_tool_calls

logger = logging.getLogger(__name__)
chat_router = APIRouter(prefix="/chat", tags=["chat"])

# These tools only read data. Interrupted calls may be repeated while resuming
# an unfinished checkpoint; never automatically replay an unknown/write tool.
RECOVERABLE_TOOLS = {
    "get_user_info", "get_user_department", "search_handbook",
}
CHAT_FAILURE = "助手未能完成这次请求，请检查模型配置后重试。"
UNRECOVERABLE_HISTORY = (
    "这段会话存在无法安全恢复的工具调用记录，请新建一个会话再提问。"
    "你刚才的消息未提交。"
)
REGENERATION_CONFLICT = "只能重新生成已完成会话的最后一条助手回复，请先完成当前请求。"


class ChatStreamingResponse(StreamingResponse):
    """Release the reservation even if the connection fails before iteration."""

    def __init__(self, content, registry: AgentRegistry, key: str, token: object):
        super().__init__(content, media_type="text/event-stream", headers={
            "Cache-Control": "no-cache", "X-Accel-Buffering": "no",
        })
        self.registry, self.key, self.token = registry, key, token

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                close = getattr(self.body_iterator, "aclose", None)
                if close is not None:
                    await close()
            finally:
                self.registry.release(self.key, self.token)


def thread_key(agent_id: str, thread_id: str) -> str:
    return f"{agent_id}:{thread_id}"


def has_interrupt(state) -> bool:
    return any(getattr(task, "interrupts", None) for task in getattr(state, "tasks", ()))


def pending_tool_calls(messages) -> list[dict]:
    """Reject old poisoned histories instead of fabricating missing tool results."""
    pending = {}
    for item in messages:
        if isinstance(item, ToolMessage):
            if item.tool_call_id not in pending:
                raise HTTPException(status_code=409, detail=UNRECOVERABLE_HISTORY)
            pending.pop(item.tool_call_id)
        elif isinstance(item, (AIMessage, HumanMessage)):
            # A new conversational turn cannot split a tool call/result group.
            if pending:
                raise HTTPException(status_code=409, detail=UNRECOVERABLE_HISTORY)
            if isinstance(item, AIMessage):
                for call in item.tool_calls:
                    identifier = call.get("id")
                    if not identifier or identifier in pending or not call.get("name"):
                        raise HTTPException(status_code=409, detail=UNRECOVERABLE_HISTORY)
                    pending[identifier] = call
    return list(pending.values())


def check_recoverable_tools(pending) -> None:
    if any(call["name"] not in RECOVERABLE_TOOLS for call in pending):
        raise HTTPException(
            status_code=409,
            detail="这段会话中有无法自动重试的未完成操作，请新建一个会话再提问。你刚才的消息未提交。",
        )


async def prepare(user: UserInput, registry: AgentRegistry):
    config = {
        "configurable": {
            **user.agent_config,
            "thread_id": thread_key(user.agent_id, user.thread_id),
            "model": settings.DEFAULT_MODEL,
        },
        "run_id": uuid4(),
        "recursion_limit": 40,
    }
    try:
        graph = registry.get(user.agent_id)
        state = await graph.aget_state(config)
        messages = (getattr(state, "values", None) or {}).get("messages", [])
        pending = pending_tool_calls(messages)
        if user.regenerate:
            # Regeneration is a new model run for the existing last human turn.
            # Never treat it as approval for an interrupt or replay pending tools.
            if (has_interrupt(state) or getattr(state, "next", ()) or pending
                    or not messages or not isinstance(messages[-1], AIMessage)):
                raise HTTPException(status_code=409, detail=REGENERATION_CONFLICT)
            last_human = next((i for i in range(len(messages) - 1, -1, -1)
                               if isinstance(messages[i], HumanMessage)), None)
            if last_human is None or last_human == len(messages) - 1:
                raise HTTPException(status_code=409, detail=REGENERATION_CONFLICT)
            previous_reply = messages[last_human + 1:]
            if any(not item.id for item in previous_reply):
                raise HTTPException(status_code=409, detail=REGENERATION_CONFLICT)
            # Update as START so conditional model edges never evaluate a
            # HumanMessage as if it were a completed AI response. Resume the
            # scheduled entry node without appending another human message.
            await graph.aupdate_state(config, {
                "messages": [RemoveMessage(id=item.id) for item in previous_reply],
            }, as_node=START)
            return graph, {"input": None, "config": config}
        if has_interrupt(state):
            data = Command(resume=user.message)
        else:
            unfinished = getattr(state, "next", ())
            if pending and not unfinished:
                raise HTTPException(status_code=409, detail=UNRECOVERABLE_HISTORY)
            # Recover tool work only. A failed model call without tool results
            # may accept a new turn, allowing the user to correct their request.
            if pending or (unfinished and messages and isinstance(messages[-1], ToolMessage)):
                check_recoverable_tools(pending)
                # Resume existing tasks before adding a new HumanMessage. In
                # particular, a cancelled ToolNode can leave unmatched calls.
                # The checkpointer skips nodes whose results were committed.
                await graph.ainvoke(None, {**config, "run_id": uuid4()})
                state = await graph.aget_state(config)
                if has_interrupt(state) or getattr(state, "next", ()):
                    raise HTTPException(
                        status_code=409,
                        detail="上一次请求还在等待输入，需要先处理它才能继续这段会话。你刚才的消息未提交；如需回应待处理的请求，请重新发送。",
                    )
                if pending_tool_calls((getattr(state, "values", None) or {}).get("messages", [])):
                    raise HTTPException(status_code=409, detail=UNRECOVERABLE_HISTORY)
            data = {"messages": [HumanMessage(content=user.message)]}
        return graph, {"input": data, "config": config}
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning("Chat preparation failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=503, detail=CHAT_FAILURE) from exc


def event(kind: str, content=None) -> str:
    return "data: " + json.dumps({"type": kind, "content": content}, ensure_ascii=False) + "\n\n"


@chat_router.get("/agents")
async def get_agents():
    return [{"key": key, "description": description} for key, description in AGENT_DESCRIPTIONS.items()]


@chat_router.post("/invoke", response_model=ChatMessage)
async def invoke(user_input: UserInput, request: Request):
    registry = request.app.state.agents
    user = user_input.model_copy(update={"thread_id": user_input.thread_id or str(uuid4())})
    with registry.reserve(thread_key(user.agent_id, user.thread_id)):
        graph, kwargs = await prepare(user, registry)
        try:
            response = await graph.ainvoke(**kwargs)
            if response.get("__interrupt__"):
                message = AIMessage(content=str(response["__interrupt__"][0].value))
            else:
                message = response["messages"][-1]
            result = langchain_to_chat_message(message)
            result.thread_id = user.thread_id
            result.run_id = str(kwargs["config"]["run_id"])
            return result
        except Exception as exc:
            logger.warning("Chat invocation failed (%s)", type(exc).__name__)
            raise HTTPException(status_code=503, detail=CHAT_FAILURE) from exc


async def message_generator(user: StreamInput, graph, kwargs, registry: AgentRegistry, token: object) -> AsyncGenerator[str, None]:
    key = thread_key(user.agent_id, user.thread_id)
    try:
        yield event("metadata", {"thread_id": user.thread_id, "run_id": str(kwargs["config"]["run_id"])})
        async for mode, update in graph.astream(**kwargs, stream_mode=["updates", "messages", "custom"]):
            if mode == "messages":
                message, metadata = update
                if (not user.stream_tokens or "skip_stream" in metadata.get("tags", [])
                        or metadata.get("langgraph_node") in {"prepare_memory", "ground", "verify", "remember"}):
                    continue
                if isinstance(message, AIMessageChunk):
                    content = convert_message_content_to_string(remove_tool_calls(message.content))
                    if content:
                        yield event("token", content)
                continue

            messages = []
            if mode == "custom" and hasattr(update, "content"):
                messages = [update]
            elif mode == "updates":
                for node, values in update.items():
                    if node == "__interrupt__":
                        messages.extend(AIMessage(content=str(item.value)) for item in values)
                        continue
                    if node in {"math_agent", "code_agent", "general_agent"} or not isinstance(values, dict):
                        continue
                    items = values.get("messages", [])
                    if not isinstance(items, (list, tuple)):
                        items = [items]
                    if node == "supervisor":
                        if items and isinstance(items[-1], ToolMessage):
                            items = items[-2:] if len(items) > 1 else items
                        else:
                            items = items[-1:]
                    messages.extend(items)
            for item in messages:
                if isinstance(item, (HumanMessage, RemoveMessage)):
                    continue
                converted = langchain_to_chat_message(item)
                converted.run_id = str(kwargs["config"]["run_id"])
                converted.thread_id = user.thread_id
                yield event("message", converted.model_dump())
        yield event("end")
    except (asyncio.CancelledError, GeneratorExit):
        raise
    except Exception as exc:
        logger.warning("Chat stream failed (%s)", type(exc).__name__)
        yield event("error", CHAT_FAILURE)
        yield event("end")
    finally:
        registry.release(key, token)


@chat_router.post("/stream")
async def stream(user_input: StreamInput, request: Request):
    registry: AgentRegistry = request.app.state.agents
    user = user_input.model_copy(update={"thread_id": user_input.thread_id or str(uuid4())})
    key = thread_key(user.agent_id, user.thread_id)
    token = registry.acquire(key)
    try:
        graph, kwargs = await prepare(user, registry)
    except BaseException:
        registry.release(key, token)
        raise
    return ChatStreamingResponse(message_generator(user, graph, kwargs, registry, token), registry, key, token)


@chat_router.delete("/threads/{thread_id}", status_code=204)
async def delete_thread(
    thread_id: str, request: Request,
    agent_id: AgentId = Query(default="oa-assistant"),
):
    registry: AgentRegistry = request.app.state.agents
    key = thread_key(agent_id, thread_id)
    with registry.reserve(key):
        await registry.checkpointer.adelete_thread(key)
        try:
            await store.delete_summary(key)
        except Exception as exc:
            logger.warning("Conversation summary deletion failed (%s)", type(exc).__name__)
    return Response(status_code=204)
