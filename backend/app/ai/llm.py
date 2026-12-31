from functools import cache
from typing import Any

from langchain_community.chat_models import ChatTongyi, FakeListChatModel
from langchain_deepseek import ChatDeepSeek
from langchain_ollama import ChatOllama
from langchain_openai import ChatOpenAI

from core.config import settings


class FakeToolModel(FakeListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


@cache
def get_model(model_name: str):
    if model_name in {"gpt-4o-mini", "gpt-4o"}:
        return ChatOpenAI(
            model=model_name, temperature=0.5, streaming=True,
            api_key=settings.OPENAI_API_KEY, base_url=settings.OPENAI_BASE_URL,
        )
    if model_name == "deepseek-chat":
        return ChatDeepSeek(
            model=model_name, temperature=0.5, streaming=True,
            api_key=settings.DEEPSEEK_API_KEY,
        )
    if model_name == "ollama":
        if not settings.OLLAMA_MODEL:
            raise ValueError("Set OLLAMA_MODEL")
        kwargs: dict[str, Any] = {"model": settings.OLLAMA_MODEL, "temperature": 0.5}
        if settings.OLLAMA_BASE_URL:
            kwargs["base_url"] = settings.OLLAMA_BASE_URL
        return ChatOllama(**kwargs)
    if model_name in {"qwen-plus", "qwen-max"}:
        return ChatTongyi(
            model=model_name, streaming=True,
            api_key=settings.DASHSCOPE_API_KEY,
            model_kwargs={"temperature": 0.5},
        )
    if model_name == "fake":
        return FakeToolModel(responses=["This is a test response from the fake model."])
    raise ValueError("Unsupported model configuration")
