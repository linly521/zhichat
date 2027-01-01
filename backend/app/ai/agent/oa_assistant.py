from datetime import datetime

from langchain_core.messages import AIMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode

from ai.llm import get_model
from ai.tools.oa_tools import get_user_department, get_user_info, search_handbook
from core.config import settings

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


async def call_model(state: MessagesState, config: RunnableConfig):
    model = get_model(config.get("configurable", {}).get("model", settings.DEFAULT_MODEL))
    prompt = SystemMessage(content=instructions.format(current_time=datetime.now().isoformat()))
    response = await model.bind_tools(tools).ainvoke([prompt, *state["messages"]], config)
    return {"messages": [response]}


def next_node(state: MessagesState):
    message = state["messages"][-1]
    if not isinstance(message, AIMessage):
        raise TypeError("Expected an assistant message")
    return "tools" if message.tool_calls else "done"


def build_agent(checkpointer: BaseCheckpointSaver):
    graph = StateGraph(MessagesState)
    graph.add_node("model", call_model)
    graph.add_node("tools", ToolNode(tools=tools))
    graph.set_entry_point("model")
    graph.add_edge("tools", "model")
    graph.add_conditional_edges("model", next_node, {"tools": "tools", "done": END})
    return graph.compile(checkpointer=checkpointer, name="oa_assistant")
