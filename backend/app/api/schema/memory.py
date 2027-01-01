from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class MemoryOut(BaseModel):
    id: int
    kind: str = Field(max_length=20)
    key: str = Field(max_length=50)
    content: str = Field(max_length=500)
    quote: str = Field(max_length=500)
    status: Literal["active", "superseded"]
    superseded_by: int | None
    source_thread_id: str = Field(max_length=200)
    created_at: datetime
    updated_at: datetime


class SummaryOut(BaseModel):
    thread_key: str = Field(max_length=300)
    summary: str = Field(max_length=8000)
    covered_messages: int = Field(ge=0)
    updated_at: datetime
