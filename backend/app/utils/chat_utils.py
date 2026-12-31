from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.messages import ChatMessage as LangchainChatMessage

from api.schema.chatSchema import ChatMessage


def convert_message_content_to_string(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(
        item if isinstance(item, str) else item.get("text", "") if item.get("type") == "text" else ""
        for item in content
    )


def langchain_to_chat_message(message: BaseMessage) -> ChatMessage:
    common = {
        "id": message.id,
        "content": convert_message_content_to_string(message.content),
    }
    if isinstance(message, AIMessage):
        return ChatMessage(type="ai", tool_calls=message.tool_calls, **common)
    if isinstance(message, HumanMessage):
        return ChatMessage(type="human", **common)
    if isinstance(message, ToolMessage):
        return ChatMessage(type="tool", tool_call_id=message.tool_call_id, **common)
    if isinstance(message, LangchainChatMessage) and message.role == "custom":
        return ChatMessage(type="custom", **common)
    raise ValueError("Unsupported message type")


def remove_tool_calls(content):
    if isinstance(content, str):
        return content
    return [item for item in content if isinstance(item, str) or item.get("type") != "tool_use"]
