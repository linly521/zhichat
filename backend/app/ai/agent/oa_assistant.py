from dataclasses import asdict
from datetime import datetime
import logging
from uuid import uuid4

from langchain_core.messages import AIMessage, HumanMessage, RemoveMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from ai.llm import get_model
from ai.memory import context, extraction, store, summarizer
from ai.rag import grounding
from ai.rag.hybrid_retrieval import aretrieve_handbook
from ai.tools.oa_tools import get_user_department, get_user_info, search_handbook
from core.config import settings
from utils.chat_utils import convert_message_content_to_string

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
    """Conversation state with memory and evidence injected into the system prompt."""

    memory_block: str
    evidence: list
    evidence_ready: bool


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
    messages = state["messages"]
    update: dict = {}
    if messages and isinstance(messages[-1], HumanMessage):
        # Evidence belongs to one question, not the entire checkpointed thread.
        update.update(evidence=[], evidence_ready=False)
    if not settings.MEMORY_ENABLED:
        return {**update, "memory_block": ""}
    thread_key = _thread_key(config)
    summary = await store.load_summary(thread_key)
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


async def ground(state: OAState, config: RunnableConfig):
    """Retrieve handbook evidence before the model decides whether to use tools."""
    if not settings.GROUNDING_ENABLED:
        return {}
    message = state["messages"][-1]
    if not isinstance(message, HumanMessage):
        return {}
    text = message.content if isinstance(message.content, str) else ""
    if not grounding.is_handbook_question(text):
        return {}
    query = text.strip()[:500]
    try:
        documents = await aretrieve_handbook(query)
        items = grounding.evidence_from_documents(documents)
        if len(items) < settings.GROUNDING_MIN_EVIDENCE:
            items = []
        call_id = f"call_handbook_{uuid4().hex[:8]}"
        return {
            "messages": [
                AIMessage(content="", tool_calls=[{
                    "name": "search_handbook", "args": {"query": query},
                    "id": call_id, "type": "tool_call",
                }]),
                ToolMessage(
                    content=grounding.format_passages(items) if items else "未找到相关手册内容，请补充具体的问题或关键词。",
                    tool_call_id=call_id, name="search_handbook",
                ),
            ],
            "evidence": [asdict(item) for item in items],
            "evidence_ready": True,
        }
    except Exception as exc:
        logger.warning("Handbook grounding skipped (%s)", type(exc).__name__)
        return {}


async def call_model(state: OAState, config: RunnableConfig):
    model = get_model(config.get("configurable", {}).get("model", settings.DEFAULT_MODEL))
    prompt = instructions.format(current_time=datetime.now().isoformat())
    block = state.get("memory_block") or ""
    if block:
        prompt = f"{prompt}\n\n{context.MEMORY_SYSTEM_HINT}\n\n{block}"
    if state.get("evidence_ready"):
        items = [grounding.EvidenceItem(**item) for item in state.get("evidence", [])]
        if items:
            rules = (
                "本次回答由系统预先检索手册，证据见【检索证据】。只能使用证据里的事实，"
                "禁止补充任何未出现在证据中的数字、条号、页码、文件名。"
                "每条结论后必须写 [文件名，第N页]，页码只能取证据里给出的。"
                "证据不足以回答时，直接说明手册中没有找到相关内容，并给出一个可执行的下一步；"
                "这种「没有找到」的说明不要附任何引用。"
            )
        else:
            rules = (
                "系统已检索过手册但没有相关片段。禁止用自身知识回答制度问题，"
                "直接说明手册中没有找到相关内容，建议换个关键词或咨询 HR，不要附任何引用。"
            )
        prompt = f"{prompt}\n\n{rules}\n\n【检索证据】\n{grounding.format_passages(items)}"
    response = await model.bind_tools(tools).ainvoke([SystemMessage(content=prompt), *state["messages"]], config)
    return {"messages": [response]}


async def verify(state: OAState, config: RunnableConfig):
    """Replace invalid citations with a checked rewrite or an evidence-only fallback."""
    if not settings.GROUNDING_ENABLED or not state.get("evidence_ready"):
        return {}
    message = state["messages"][-1]
    if not isinstance(message, AIMessage) or message.tool_calls:
        return {}
    items = [grounding.EvidenceItem(**item) for item in state.get("evidence", [])]
    answer = convert_message_content_to_string(message.content)
    if grounding.declares_missing(answer):
        # "Not in the handbook" claims nothing, so a source label only misleads.
        cleaned = grounding.strip_citations(answer)
        if cleaned and cleaned != answer:
            return {"messages": [AIMessage(content=cleaned, id=message.id)]}
        return {}
    problems = grounding.citation_problems(answer, items)
    if not problems:
        return {}
    final_text = None
    messages = list(state["messages"])
    for _ in range(settings.GROUNDING_MAX_RETRY):
        try:
            model = get_model(config.get("configurable", {}).get("model", settings.DEFAULT_MODEL))
            correction = SystemMessage(content=(
                "上一版回答引用了检索结果里不存在的来源或没有标注来源。"
                "只能依据【检索证据】重写回答，不得补充证据中没有的事实、数字、条号或文件名；"
                "每条结论后标注 [文件名，第N页]，只能使用证据中的真实页码。"
                "证据不足时说明手册中没有找到相关内容，并建议换个关键词或咨询 HR，这种说明不要附引用。"
                f"\n引用问题：{'；'.join(problems)}\n\n【检索证据】\n{grounding.format_passages(items)}"
            ))
            response = await model.bind_tools(tools).ainvoke(
                [*messages, correction],
                {**config, "tags": [*config.get("tags", []), "skip_stream"]},
            )
            if not isinstance(response, AIMessage) or response.tool_calls:
                continue
            answer = convert_message_content_to_string(response.content)
            problems = grounding.citation_problems(answer, items)
            if not problems:
                final_text = answer
                break
            messages[-1] = response
        except Exception as exc:
            logger.warning("Handbook answer rewrite failed (%s)", type(exc).__name__)
            break
    if final_text is None:
        final_text = grounding.fallback_answer(items)
    # add_messages replaces the original answer instead of appending a new bubble.
    return {"messages": [AIMessage(content=final_text, id=message.id)]}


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
    return "tools" if message.tool_calls else "verify"


def build_agent(checkpointer: BaseCheckpointSaver):
    graph = StateGraph(OAState)
    graph.add_node("prepare_memory", prepare_memory)
    graph.add_node("ground", ground)
    graph.add_node("model", call_model)
    graph.add_node("tools", ToolNode(tools=tools))
    graph.add_node("verify", verify)
    graph.add_node("remember", remember)
    graph.set_entry_point("prepare_memory")
    graph.add_edge("prepare_memory", "ground")
    graph.add_edge("ground", "model")
    graph.add_edge("tools", "model")
    graph.add_conditional_edges("model", next_node, {"tools": "tools", "verify": "verify"})
    graph.add_edge("verify", "remember")
    graph.add_edge("remember", END)
    return graph.compile(checkpointer=checkpointer, name="oa_assistant")
