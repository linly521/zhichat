from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.prebuilt import create_react_agent
from langgraph_supervisor import create_supervisor
from langgraph_supervisor.handoff import create_forward_message_tool

from ai.llm import get_model
from core.config import settings


def build_agent(checkpointer: BaseCheckpointSaver):
    model = get_model(settings.DEFAULT_MODEL)
    experts = [
        create_react_agent(
            model=model,
            tools=[],
            name=name,
            prompt=prompt,
        ).with_config(tags=["skip_stream"])
        for name, prompt in [
            ("math_agent", "You are a mathematics expert. Answer mathematical questions accurately. Always reply in Simplified Chinese (简体中文) unless the user explicitly asks for another language."),
            ("code_agent", "You are a programming expert. Explain and solve programming problems. Always reply in Simplified Chinese (简体中文) unless the user explicitly asks for another language."),
            ("general_agent", "You are a general assistant. Answer questions outside mathematics and programming. Always reply in Simplified Chinese (简体中文) unless the user explicitly asks for another language."),
        ]
    ]
    supervisor = create_supervisor(
        agents=experts,
        model=model,
        output_mode="last_message",
        prompt=(
            "Choose the appropriate expert for the user's question. "
            "Use math_agent for mathematics, code_agent for programming, and general_agent for other questions. "
            "Call one expert at a time. When the expert has answered, return or forward that answer. "
            "Always answer the user in Simplified Chinese (简体中文) unless the user explicitly asks for another language."
        ),
        add_handoff_back_messages=False,
        parallel_tool_calls=False,
        tools=[create_forward_message_tool("supervisor")],
    )
    return supervisor.compile(checkpointer=checkpointer, name="multi_agent_supervisor")
