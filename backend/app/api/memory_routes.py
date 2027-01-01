from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status

from ai.memory import store
from api.schema.memory import MemoryOut, SummaryOut

memory_router = APIRouter(prefix="/memory", tags=["memory"])


@memory_router.get("", response_model=list[MemoryOut])
async def get_memories(
    status: Literal["active", "superseded", "all"] = "active",
    thread_id: str | None = Query(default=None, min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$"),
    limit: int = Query(default=50, ge=1, le=200),
):
    records = await store.list_memories(status=status, thread_id=thread_id, limit=limit)
    return [MemoryOut(**record, source_thread_id=record["thread_id"]) for record in records]


@memory_router.get("/summary", response_model=SummaryOut)
async def get_summary(
    thread_id: str = Query(..., min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$"),
    agent_id: str = Query(default="oa-assistant", min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_-]+$"),
):
    key = f"{agent_id}:{thread_id}"
    summary = await store.load_summary(key)
    if summary is None:
        raise HTTPException(status_code=404, detail="会话摘要不存在")
    return {"thread_key": key, **summary}


@memory_router.delete("/summary", status_code=status.HTTP_204_NO_CONTENT)
async def delete_summary(
    thread_id: str = Query(..., min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$"),
    agent_id: str = Query(default="oa-assistant", min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_-]+$"),
):
    await store.delete_summary(f"{agent_id}:{thread_id}")


@memory_router.delete("/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_memory(memory_id: int):
    if not await store.delete_memory(memory_id):
        raise HTTPException(status_code=404, detail="记忆不存在")
