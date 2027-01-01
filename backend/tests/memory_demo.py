"""End-to-end demo of layered memory through the real agent graph.

The graph is the production one (``ai.agent.oa_assistant.build_agent``); only the
chat model, the summariser and the fact extractor are scripted, so the run is
deterministic, offline and free. Temporary databases are used, never your data.
Run it from ``backend/``:

    uv run --frozen python -X utf8 -E tests/memory_demo.py
"""

import asyncio
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

BACKEND = Path(__file__).resolve().parents[1]
SCRATCH = Path(tempfile.mkdtemp(prefix="zhichat-memory-demo-"))
os.environ.update({
    "DATABASE_URL": f"sqlite+aiosqlite:///{(SCRATCH / 'demo.sqlite3').as_posix()}",
    "CHECKPOINT_PATH": str(SCRATCH / "demo-checkpoints.sqlite3"),
    "CHROMA_PATH": str(SCRATCH / "unused-vectors"),
    "DEFAULT_MODEL": "qwen-plus",
    "EMBEDDING_MODEL": "text-embedding-v3",
    "EMBEDDING_PROVIDER": "dashscope",
    "DASHSCOPE_API_KEY": "offline-demo-key",
    "OPENAI_API_KEY": "offline-demo-key",
    "DEEPSEEK_API_KEY": "offline-demo-key",
    "RERANK_ENABLED": "false",
    "DEV": "false",
    "DEBUG": "false",
    "LANGCHAIN_TRACING": "false",
    "LANGCHAIN_TRACING_V2": "false",
    "LANGSMITH_TRACING": "false",
    "ANONYMIZED_TELEMETRY": "false",
})
if str(BACKEND / "app") not in sys.path:
    sys.path.insert(0, str(BACKEND / "app"))

from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatResult  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

from ai.agent import oa_assistant  # noqa: E402
from ai.memory import extraction, store, summarizer  # noqa: E402
from core.config import settings  # noqa: E402
from db.database import async_engine, create_db_and_tables  # noqa: E402

SUMMARY = "用户目标：确认年假天数\n已确认事实：年假条款在手册第 1 页，第 1 轮里提到过\n未决问题：今年剩余可休天数"
SYSTEM_PROMPTS: list[str] = []


class RecordingModel(BaseChatModel):
    """Answers like a real model and keeps the system prompt of every call."""

    @property
    def _llm_type(self):
        return "offline-recording-model"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        system = next((item for item in messages if isinstance(item, SystemMessage)), None)
        SYSTEM_PROMPTS.append(str(system.content) if system is not None else "")
        humans = [item for item in messages if isinstance(item, HumanMessage)]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=f"收到（当前窗口 {len(humans)} 轮原文）"))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


class ScriptedReply(BaseChatModel):
    """Stands in for the summariser and the fact extractor; the reply is editable."""

    reply: str = ""

    @property
    def _llm_type(self):
        return "offline-scripted-reply"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.reply))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


def block_of(prompt: str) -> str:
    marker = "【本次会话早期对话摘要】"
    other = "【长期记忆"
    start = min([index for index in (prompt.find(marker), prompt.find(other)) if index >= 0], default=-1)
    return "<未注入记忆块>" if start < 0 else prompt[start:].replace("\n", " | ")


def show_block(label: str, prompt: str) -> None:
    print(f"[{label}] 注入的记忆块：{block_of(prompt)}")


async def ask(graph, question: str, thread: str) -> None:
    await graph.ainvoke(
        {"messages": [HumanMessage(content=question)]},
        {"configurable": {"thread_id": f"oa-assistant:{thread}", "model": "qwen-plus"}},
    )


async def window_state(graph, thread: str) -> list[str]:
    state = await graph.aget_state({"configurable": {"thread_id": f"oa-assistant:{thread}"}})
    return [item.content for item in state.values["messages"] if isinstance(item, HumanMessage)]


async def summary_row(thread: str):
    return await store.load_summary(f"oa-assistant:{thread}")


async def main() -> None:
    await create_db_and_tables()
    chat_model = RecordingModel()
    summary_model = ScriptedReply(reply=SUMMARY)
    fact_model = ScriptedReply(reply='{"facts": []}')
    graph = oa_assistant.build_agent(MemorySaver())

    with patch.object(oa_assistant, "get_model", lambda *a, **k: chat_model), \
            patch.object(summarizer, "get_model", lambda *a, **k: summary_model), \
            patch.object(extraction, "get_model", lambda *a, **k: fact_model):
        settings.MEMORY_WINDOW_TURNS = 2
        settings.MEMORY_CONTEXT_CHAR_BUDGET = 10_000

        print("=" * 78)
        print("场景一：工作记忆窗口（MEMORY_WINDOW_TURNS=2）→ 超出部分压成摘要")
        print("=" * 78)
        for turn in range(1, 6):
            await ask(graph, f"第{turn}轮问题：年假还剩几天？", "window")
            if turn == 1 or turn >= 3:
                kept = await window_state(graph, "window")
                row = await summary_row("window")
                print(f"第{turn}轮后 原文保留={kept} 摘要覆盖消息数={(row or {}).get('covered_messages', 0)}")
        show_block("第5轮", SYSTEM_PROMPTS[-1])
        row = await summary_row("window")
        print(f"SQLite conversation_summary: {row['summary'].replace(chr(10), ' | ')}")
        print()

        print("=" * 78)
        print("场景二：30 轮长对话 → 早期内容保留在摘要里，上下文只有最近 2 轮")
        print("=" * 78)
        for turn in range(1, 31):
            await ask(graph, f"第{turn}轮：第 1 轮我说过年假在第 1 页", "long")
        print(f"原文保留={await window_state(graph, 'long')}")
        row = await summary_row("long")
        print(f"摘要覆盖消息数={row['covered_messages']}  摘要含“第 1 轮”：{'第 1 轮' in row['summary']}")
        show_block("第30轮", SYSTEM_PROMPTS[-1])
        print()

        print("=" * 78)
        print("场景三：跨会话回忆 —— 会话 A 说“记住我叫张三”，会话 B 新开会话问名字")
        print("=" * 78)
        fact_model.reply = '{"facts": [{"kind": "name", "key": "名字", "content": "张三", "quote": "记住我叫张三"}]}'
        await ask(graph, "记住我叫张三，以后叫我名字就行", "conversation-a")
        stored = await store.list_memories(status="all")
        print(f"写入长期记忆：{[(item['key'], item['content'], item['source_thread_id'] if 'source_thread_id' in item else item['thread_id']) for item in stored]}")
        await ask(graph, "我叫什么？", "conversation-b")
        show_block("会话B", SYSTEM_PROMPTS[-1])
        print()

        print("=" * 78)
        print("场景四：冲突以最新为准 —— 旧记忆标记 superseded，不删除")
        print("=" * 78)
        fact_model.reply = '{"facts": [{"kind": "preference", "key": "偏好:语言", "content": "中文", "quote": "我偏好中文"}]}'
        await ask(graph, "记住我偏好中文回答", "conversation-c")
        fact_model.reply = '{"facts": [{"kind": "preference", "key": "偏好:语言", "content": "英文", "quote": "我偏好英文"}]}'
        await ask(graph, "改一下，记住我偏好英文", "conversation-d")
        for item in await store.list_memories(status="all"):
            print(f"  id={item['id']} key={item['key']} content={item['content']} status={item['status']} superseded_by={item['superseded_by']}")
        await ask(graph, "我偏好什么语言？", "conversation-e")
        show_block("会话E", SYSTEM_PROMPTS[-1])
        print()

        print("=" * 78)
        print("场景五：防污染 —— 临时信息、模型推测都不写入长期记忆")
        print("=" * 78)
        fact_model.reply = '{"facts": [{"kind": "fact", "key": "临时", "content": "下午请假", "quote": "我今天下午请假"}]}'
        await ask(graph, "我今天下午请假", "conversation-f")
        fact_model.reply = '{"facts": [{"kind": "fact", "key": "偏好:饮料", "content": "用户喜欢咖啡", "quote": "用户喜欢咖啡"}]}'
        await ask(graph, "记住我的工号是 A001", "conversation-g")
        print("conversation-f/g 之后的全部记忆：")
        for item in await store.list_memories(status="all"):
            print(f"  id={item['id']} kind={item['kind']} content={item['content']} quote={item['quote']}")
        print("说明：临时信息没有表行；推测内容被丢弃，只保留用户原句作 note")
        print()

        print("=" * 78)
        print("场景六：MEMORY_ENABLED=false → 不裁剪、不写记忆、不注入")
        print("=" * 78)
        settings.MEMORY_ENABLED = False
        before = len(SYSTEM_PROMPTS)
        for turn in range(1, 5):
            await ask(graph, f"第{turn}轮（关闭记忆）", "disabled")
        print(f"原文保留={await window_state(graph, 'disabled')}")
        print(f"摘要行={await summary_row('disabled')} 注入记忆块={'【长期记忆' in SYSTEM_PROMPTS[before]}")
        settings.MEMORY_ENABLED = True

    await async_engine.dispose()
    print()
    print("=" * 78)
    print("演示结束：临时库已随进程释放，未触碰真实 database.db 与 chroma_db")
    print("=" * 78)


if __name__ == "__main__":
    asyncio.run(main())
