"""End-to-end demo of tool-call validation and retry through the real agent graph.

The agent graph is the production one (``ai.agent.oa_assistant.build_agent``);
only the chat model is scripted so the demo is deterministic and offline.
Run it from ``backend/``:

    uv run --frozen python -X utf8 -E tests/tool_validation_demo.py
"""

import asyncio
import sys
from contextlib import ExitStack
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND / "app") not in sys.path:
    sys.path.insert(0, str(BACKEND / "app"))

from unittest.mock import patch  # noqa: E402

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

from ai.agent import oa_assistant  # noqa: E402
from ai.tools import metrics, oa_tools  # noqa: E402
from ai.tools.retry import retry_tracker  # noqa: E402


def broken_session():
    """Stand-in for a database outage, including an internal-only detail."""
    raise RuntimeError("database is locked: D:/private/path")


class ScriptedModel:
    """Return prepared assistant messages in order, like a real tool-calling model."""

    def __init__(self, script: list[AIMessage]):
        self._script = list(script)

    def bind_tools(self, tools):
        return self

    async def ainvoke(self, messages, config=None):
        return self._script.pop(0)


def tool_call(name: str, args: dict, call_id: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def shorten(value: str, limit: int = 220) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def run(title: str, thread: str, script: list[AIMessage], question: str, extra_patches=None) -> None:
    print("=" * 78)
    print(title)
    print("=" * 78)
    print(f"[用户] {question}")
    graph = oa_assistant.build_agent(MemorySaver())
    model = ScriptedModel(script)
    with ExitStack() as stack:
        stack.enter_context(patch.object(oa_assistant, "get_model", lambda *_args, **_kwargs: model))
        for item in extra_patches or []:
            stack.enter_context(item)
        async for update in graph.astream(
            {"messages": [HumanMessage(content=question)]},
            {"configurable": {"thread_id": thread}},
            stream_mode="updates",
        ):
            for node, payload in update.items():
                for message in payload.get("messages", []):
                    if isinstance(message, AIMessage) and message.tool_calls:
                        for call in message.tool_calls:
                            print(f"[模型 → 工具 {node}] {call['name']} {call['args']}")
                    elif isinstance(message, ToolMessage):
                        print(f"[工具返回 → 模型] {shorten(message.content)}")
                    elif isinstance(message, AIMessage):
                        print(f"[模型回答] {shorten(message.content)}")
    print()


async def main() -> None:
    retry_tracker.clear()
    metrics.reset()

    await run(
        "场景一：工号传成字符串 → 结构化错误 → 模型改用正确 ID → 查询成功",
        "demo-retry-success",
        [
            tool_call("get_user_info", {"user_name": "jack", "employee_id": "abc"}, "call-1"),
            tool_call("get_user_info", {"user_name": "jack", "employee_id": 1}, "call-2"),
            AIMessage(content="jack 在人力资源部，工号 1，状态为在职（status=2）。"),
        ],
        "查一下 jack 的信息，员工 ID 我记成 abc 了。",
    )

    await run(
        "场景二：连续三次参数错误 → 达到重试上限 → 停止猜测、转问用户",
        "demo-retry-exhausted",
        [
            tool_call("get_user_info", {"user_name": "jack", "employee_id": "abc"}, "call-1"),
            tool_call("get_user_info", {"user_name": "jack", "employee_id": "abc"}, "call-2"),
            tool_call("get_user_info", {"user_name": "jack", "employee_id": "abc"}, "call-3"),
            AIMessage(content="抱歉，员工 ID 我连续三次没能传对。请直接给我准确的员工 ID 或工号，我再查。"),
        ],
        "查一下 jack 的信息，ID 是 abc。",
    )

    await run(
        "场景三：业务无结果（查无此人）→ 不重试，如实回答",
        "demo-business-miss",
        [
            tool_call("get_user_department", {"user_name": "不存在的人"}, "call-1"),
            AIMessage(content="公司里没有查到叫“不存在的人”的员工，请确认姓名或提供工号。"),
        ],
        "不存在的人在哪个部门？",
    )

    await run(
        "场景四：系统异常 → 不重试，返回友好错误且不泄露内部细节",
        "demo-system-error",
        [
            tool_call("get_user_info", {"user_name": "jack"}, "call-1"),
            AIMessage(content="员工信息查询暂时不可用，请稍后再试。"),
        ],
        "帮我查一下 jack 的资料。",
        extra_patches=[patch.object(oa_tools, "async_session_maker", broken_session)],
    )

    print("=" * 78)
    print("调用指标（metrics.snapshot）")
    print("=" * 78)
    for tool_name, counters in sorted(metrics.snapshot().items()):
        print(f"{tool_name}: {counters}")


if __name__ == "__main__":
    asyncio.run(main())
