from datetime import datetime

from sqlmodel import Field, SQLModel


class ConversationSummary(SQLModel, table=True):
    __tablename__ = "conversation_summary"

    thread_key: str = Field(primary_key=True, max_length=300)
    summary: str = Field(max_length=8000)
    covered_messages: int = Field(default=0, ge=0)
    updated_at: datetime


class MemoryRecord(SQLModel, table=True):
    __tablename__ = "long_term_memory"

    id: int | None = Field(default=None, primary_key=True)
    thread_key: str = Field(index=True, max_length=300)
    agent_id: str = Field(max_length=50)
    thread_id: str = Field(max_length=200)
    kind: str = Field(max_length=20)
    key: str = Field(max_length=50, index=True)
    content: str = Field(max_length=500)
    quote: str = Field(max_length=500)
    status: str = Field(default="active", max_length=20)
    superseded_by: int | None = Field(default=None)
    created_at: datetime
    updated_at: datetime
