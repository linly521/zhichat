from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from ai.memory.models import ConversationSummary, MemoryRecord
from db.database import async_session_maker


async def _begin_write(session: AsyncSession) -> None:
    # Serialize read-before-write operations when using SQLite.
    if session.get_bind().dialect.name == "sqlite":
        await session.execute(text("BEGIN IMMEDIATE"))


def _summary_dict(record: ConversationSummary) -> dict:
    return {
        "summary": record.summary,
        "covered_messages": record.covered_messages,
        "updated_at": record.updated_at.isoformat(),
    }


def _memory_dict(record: MemoryRecord) -> dict:
    values = record.model_dump()
    values["created_at"] = record.created_at.isoformat()
    values["updated_at"] = record.updated_at.isoformat()
    return values


async def load_summary(thread_key: str) -> dict | None:
    async with async_session_maker() as session:
        record = await session.get(ConversationSummary, thread_key)
        return _summary_dict(record) if record is not None else None


async def save_summary(thread_key: str, summary: str, covered_messages: int) -> dict:
    values = ConversationSummary.model_validate({
        "thread_key": thread_key,
        "summary": summary,
        "covered_messages": covered_messages,
        "updated_at": datetime.now(),
    })
    async with async_session_maker() as session:
        await _begin_write(session)
        record = await session.get(ConversationSummary, thread_key)
        if record is None:
            record = values
            session.add(record)
        else:
            record.summary = values.summary
            record.covered_messages = values.covered_messages
            record.updated_at = values.updated_at
        await session.commit()
        return _summary_dict(record)


async def delete_summary(thread_key: str) -> bool:
    async with async_session_maker() as session:
        await _begin_write(session)
        record = await session.get(ConversationSummary, thread_key)
        if record is None:
            return False
        await session.delete(record)
        await session.commit()
        return True


async def list_active_memories(limit: int = 20) -> list[dict]:
    return await list_memories(status="active", limit=limit)


async def add_memory(
    *, thread_key: str, agent_id: str, thread_id: str, kind: str,
    key: str, content: str, quote: str,
) -> dict:
    now = datetime.now()
    record = MemoryRecord.model_validate({
        "thread_key": thread_key, "agent_id": agent_id, "thread_id": thread_id,
        "kind": kind, "key": key, "content": content, "quote": quote,
        "created_at": now, "updated_at": now,
    })
    async with async_session_maker() as session:
        await _begin_write(session)
        query = select(MemoryRecord).where(
            MemoryRecord.key == key, MemoryRecord.status == "active",
        ).order_by(MemoryRecord.updated_at.desc(), MemoryRecord.id.desc())
        previous = list((await session.execute(query)).scalars())
        for existing in previous:
            if existing.content == content:
                return _memory_dict(existing)
        session.add(record)
        await session.flush()
        for existing in previous:
            existing.status = "superseded"
            existing.superseded_by = record.id
            existing.updated_at = now
        await session.commit()
        return _memory_dict(record)


async def list_memories(
    status: str = "active", thread_key: str | None = None, limit: int = 100,
    *, thread_id: str | None = None,
) -> list[dict]:
    query = select(MemoryRecord)
    if status != "all":
        query = query.where(MemoryRecord.status == status)
    if thread_key is not None:
        query = query.where(MemoryRecord.thread_key == thread_key)
    if thread_id is not None:
        query = query.where(MemoryRecord.thread_id == thread_id)
    query = query.order_by(MemoryRecord.updated_at.desc(), MemoryRecord.id.desc()).limit(max(0, limit))
    async with async_session_maker() as session:
        result = await session.execute(query)
        return [_memory_dict(record) for record in result.scalars()]


async def delete_memory(memory_id: int) -> bool:
    async with async_session_maker() as session:
        await _begin_write(session)
        record = await session.get(MemoryRecord, memory_id)
        if record is None:
            return False
        await session.delete(record)
        await session.commit()
        return True


async def purge_thread(thread_key: str) -> int:
    return int(await delete_summary(thread_key))
