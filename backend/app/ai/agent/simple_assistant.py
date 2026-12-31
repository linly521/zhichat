"""Direct role assistants sharing the configured model and persistent checkpoints."""

from langchain_core.messages import SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, MessagesState, StateGraph

from ai.llm import get_model
from core.config import settings

ROLE_PROMPTS = {
    "general-assistant": "You are a helpful general assistant. Help with everyday questions, writing, planning, and explanations. Be clear and honest about uncertainty.",
    "math-assistant": "You are a mathematics assistant. Solve mathematical questions carefully, state assumptions, show useful derivations, and check the result. Ask for missing problem details when needed.",
    "code-assistant": "You are a programming assistant. Help write, explain, debug, and improve code. Give practical examples, identify assumptions, and explain how to validate proposed changes.",
}


def build_agent(checkpointer: BaseCheckpointSaver, agent_id: str):
    prompt = ROLE_PROMPTS[agent_id] + " Always reply in Simplified Chinese (简体中文) unless the user explicitly asks for another language."

    async def call_model(state: MessagesState, config: RunnableConfig):
        model = get_model(config.get("configurable", {}).get("model", settings.DEFAULT_MODEL))
        response = await model.ainvoke([SystemMessage(content=prompt), *state["messages"]], config)
        return {"messages": [response]}

    graph = StateGraph(MessagesState)
    graph.add_node("model", call_model)
    graph.set_entry_point("model")
    graph.add_edge("model", END)
    return graph.compile(checkpointer=checkpointer, name=agent_id.replace("-", "_"))
