"""Settings anchored to the backend directory, independent of the launch directory."""

from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    APP_NAME: str = "智聊"
    HOST: str = "127.0.0.1"
    PORT: int = 8000
    DEV: bool = False
    DEBUG: bool = False
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"

    DATABASE_URL: str = "sqlite+aiosqlite:///resource/database.db"
    CHECKPOINT_PATH: Path = Path("resource/chat_checkpoints.sqlite3")
    CHROMA_PATH: Path = Path("resource/chroma_db")
    EMBEDDING_MODEL: str = "text-embedding-v3"
    EMBEDDING_PROVIDER: Literal["auto", "dashscope", "ollama"] = "auto"
    RETRIEVAL_VECTOR_K: int = 10
    RETRIEVAL_BM25_K: int = 10
    RETRIEVAL_FINAL_K: int = 4
    RETRIEVAL_MIN_SIMILARITY: float = 0.35
    RETRIEVAL_CONTEXT_NEIGHBORS: int = 1
    GROUNDING_ENABLED: bool = True
    GROUNDING_MAX_RETRY: int = 1
    GROUNDING_MIN_EVIDENCE: int = 1
    HANDBOOK_CHUNK_SIZE: int = 350
    HANDBOOK_CHUNK_OVERLAP: int = 50
    RERANK_ENABLED: bool = True
    RERANK_MODEL: str = "gte-rerank-v2"
    RERANK_TIMEOUT_SECONDS: float = 15.0

    DEFAULT_MODEL: str = "qwen-plus"
    OPENAI_API_KEY: str | None = None
    OPENAI_BASE_URL: str | None = None
    DEEPSEEK_API_KEY: str | None = None
    DASHSCOPE_API_KEY: str | None = None
    OLLAMA_BASE_URL: str | None = None
    OLLAMA_MODEL: str | None = None

    MEMORY_ENABLED: bool = True
    MEMORY_WINDOW_TURNS: int = 10
    MEMORY_CONTEXT_CHAR_BUDGET: int = 6000
    MEMORY_BLOCK_CHAR_BUDGET: int = 1500
    MEMORY_MAX_FACTS: int = 3
    MEMORY_SUMMARY_MODEL: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def validate_handbook_chunking(self) -> "Settings":
        if self.HANDBOOK_CHUNK_SIZE <= 0:
            raise ValueError("HANDBOOK_CHUNK_SIZE must be greater than zero.")
        if not 0 <= self.HANDBOOK_CHUNK_OVERLAP < self.HANDBOOK_CHUNK_SIZE:
            raise ValueError("HANDBOOK_CHUNK_OVERLAP must be non-negative and less than HANDBOOK_CHUNK_SIZE.")
        return self

    @model_validator(mode="after")
    def validate_grounding(self) -> "Settings":
        if not 0 <= self.GROUNDING_MAX_RETRY <= 2:
            raise ValueError("GROUNDING_MAX_RETRY must be between 0 and 2.")
        if not 0 <= self.GROUNDING_MIN_EVIDENCE <= 4:
            raise ValueError("GROUNDING_MIN_EVIDENCE must be between 0 and 4.")
        return self

    @field_validator("CHROMA_PATH", "CHECKPOINT_PATH")
    @classmethod
    def resolve_path(cls, path: Path) -> Path:
        return (BACKEND_DIR / path).resolve()

    @field_validator("DATABASE_URL")
    @classmethod
    def resolve_sqlite_database(cls, value: str) -> str:
        url = make_url(value)
        db = url.database
        if url.get_backend_name() == "sqlite" and db and db != ":memory:" and not db.startswith("file:"):
            return str(url.set(database=(BACKEND_DIR / db).resolve().as_posix()))
        return value

    @property
    def embedding_provider(self) -> str:
        if self.EMBEDDING_PROVIDER != "auto":
            return self.EMBEDDING_PROVIDER
        return "ollama" if self.EMBEDDING_MODEL == "bge-m3" else "dashscope"


settings = Settings()
