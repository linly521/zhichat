from datetime import datetime
import logging

from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from ai.llm import get_model
from ai.memory import context, extraction, store, summarizer
from ai.tools.oa_tools import get_user_department, get_user_info, search_handbook
from core.config import settings

logger = logging.getLogger(__name__)

tools = [get_user_info, get_user_department, search_handbook]

instructions = """
You are 智聊 (ZhiChat), the internal knowledge assistant of the company.
Your job is to turn company rules, handbook passages and organisation data into answers a colleague can act on.
Working style:
- Open with the direct answer in one or two sentences, then add only the detail that supports it.
- Get facts from the tools: employee records, departments and handbook passages. Never invent rules, numbers or policy text.
- When the tools return too little, say precisely what is missing and ask one focused follow-up question.
- For handbook answers, keep the source file and page reference returned by the tool so the answer can be checked.
- If several employees share a name, ask for the employee number instead of guessing.
- Correct invalid_arguments using the returned field errors only while retry is true. When retry is false, ask the user for accurate details. Treat not_found and system_error as final tool results and do not retry them. In employee results, status describes the tool outcome and employee_status preserves the employee's personnel status.
- Be warm but plain: no flattery, no filler, no restating the question.
The current local time is {current_time}.

Always reply in Simplified Chinese (简体中文) by default, even if the tools return English text.
Only switch to another language when the user explicitly asks you to.
"""


class OAState(MessagesState):
    """Conversation state plus the memory block injected into the system prompt."""

    memory_block: str


def _thread_key(config: RunnableConfig) -> str:
    return str(config.get("configurable", {}).get("thread_id") or "")


def _model_name(config: RunnableConfig) -> str:
    configurable = config.get("configurable", {})
    return settings.MEMORY_SUMMARY_MODEL or configurable.get("model") or settings.DEFAULT_MODEL


def _human_indices(messages) -> list[int]:
    return [index for index, message in enumerate(messages) if isinstance(message, HumanMessage)]


def _budget_cut(messages, budget: int) -> int | None:
    """Return the first human turn whose suffix fits the character budget."""
    used, cut = 0, None
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        used += len(str(message.content))
        if used > budget and cut is not None:
            break
        if isinstance(message, HumanMessage):
            cut = index
    return cut


def _compression_cut(messages) -> int | None:
    """Pick a safe cut point, or None when compression must be skipped."""
    indices = _human_indices(messages)
    if len(indices) < 2:
        return None
    window = max(1, settings.MEMORY_WINDOW_TURNS)
    cut = indices[-window] if len(indices) > window else None
    if summarizer.estimate_chars(messages) > settings.MEMORY_CONTEXT_CHAR_BUDGET:
        budget_cut = _budget_cut(messages, settings.MEMORY_CONTEXT_CHAR_BUDGET)
        if budget_cut is not None and budget_cut > 0:
            cut = budget_cut if cut is None else min(cut, budget_cut)
    if cut is None or not 0 < cut < len(messages) or not isinstance(messages[cut], HumanMessage):
        return None
    dropped = messages[:cut]
    # Never split a tool call from its result: the dropped prefix must be finished work.
    last = dropped[-1]
    if isinstance(last, AIMessage) and last.tool_calls:
        return None
    if any(not message.id for message in dropped):
        return None
    return cut


async def prepare_memory(state: OAState, config: RunnableConfig):
    """Load long-term memory, then compress early turns into a stored summary."""
    if not settings.MEMORY_ENABLED:
        return {"memory_block": ""}
    thread_key = _thread_key(config)
    messages = state["messages"]
    summary = await store.load_summary(thread_key)
    update: dict = {}
    cut = _compression_cut(messages)
    if cut is not None:
        try:
            merged = await summarizer.asummarize(
                messages[:cut], (summary or {}).get("summary"), _model_name(config)
            )
            covered = int((summary or {}).get("covered_messages") or 0) + cut
            await store.save_summary(thread_key, merged, covered)
            summary = {"summary": merged, "covered_messages": covered}
            update["messages"] = [RemoveMessage(id=message.id) for message in messages[:cut]]
        except Exception as exc:
            # A failed summary must never fail the conversation; keep the history.
            logger.warning("Conversation compression skipped (%s)", type(exc).__name__)
    memories = await store.list_active_memories(limit=20)
    update["memory_block"] = context.build_memory_block(
        summary, memories, settings.MEMORY_BLOCK_CHAR_BUDGET
    )
    return update


async def call_model(state: OAState, config: RunnableConfig):
    model = get_model(config.get("configurable", {}).get("model", settings.DEFAULT_MODEL))
    prompt = instructions.format(current_time=datetime.now().isoformat())
    block = state.get("memory_block") or ""
    if block:
        prompt = f"{prompt}\n\n{context.MEMORY_SYSTEM_HINT}\n\n{block}"
    response = await model.bind_tools(tools).ainvoke([SystemMessage(content=prompt), *state["messages"]], config)
    return {"messages": [response]}


async def remember(state: OAState, config: RunnableConfig):
    """Store stable facts the user stated explicitly; never block the answer."""
    if not settings.MEMORY_ENABLED:
        return {}
    last_human = next(
        (message for message in reversed(state["messages"]) if isinstance(message, HumanMessage)), None
    )
    text = last_human.content if last_human is not None and isinstance(last_human.content, str) else ""
    if not text or not extraction.should_consider(text):
        return {}
    thread_key = _thread_key(config)
    try:
        facts = await extraction.aextract_facts(text, _model_name(config), settings.MEMORY_MAX_FACTS)
        if not facts and extraction.requires_explicit_store(text):
            facts = [extraction.fallback_fact(text)]
        agent_id, _, thread_id = thread_key.partition(":")
        for fact in facts:
            await store.add_memory(
                thread_key=thread_key, agent_id=agent_id or "oa-assistant", thread_id=thread_id,
                kind=fact["kind"], key=fact["key"], content=fact["content"], quote=fact["quote"],
            )
    except Exception as exc:
        logger.warning("Long-term memory write skipped (%s)", type(exc).__name__)
    return {}


def next_node(state: OAState):
    message = state["messages"][-1]
    if not isinstance(message, AIMessage):
        raise TypeError("Expected an assistant message")
    return "tools" if message.tool_calls else "remember"


def build_agent(checkpointer: BaseCheckpointSaver):
    graph = StateGraph(OAState)
    graph.add_node("prepare_memory", prepare_memory)
    graph.add_node("model", call_model)
    graph.add_node("tools", ToolNode(tools=tools))
    graph.add_node("remember", remember)
    graph.set_entry_point("prepare_memory")
    graph.add_edge("prepare_memory", "model")
    graph.add_edge("tools", "model")
    graph.add_conditional_edges("model", next_node, {"tools": "tools", "remember": "remember"})
    graph.add_edge("remember", END)
    return graph.compile(checkpointer=checkpointer, name="oa_assistant")
