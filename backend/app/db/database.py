"""Shared asynchronous session and transaction helpers."""

from collections.abc import AsyncIterator
from typing import Annotated, TypeVar

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlmodel import SQLModel

from core.config import settings

async_engine = create_async_engine(settings.DATABASE_URL)
async_session_maker = async_sessionmaker(async_engine, expire_on_commit=False)
Record = TypeVar("Record", bound=SQLModel)


async def create_db_and_tables() -> None:
    async with async_engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)


async def get_async_session() -> AsyncIterator[AsyncSession]:
    async with async_session_maker() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_async_session)]


async def begin_personnel_write(session: AsyncSession) -> None:
    """Serialize SQLite reference checks with the corresponding mutation."""
    if session.get_bind().dialect.name == "sqlite":
        await session.execute(text("BEGIN IMMEDIATE"))


async def save_record(session: AsyncSession, record: Record) -> Record:
    session.add(record)
    await session.commit()
    await session.refresh(record)
    return record
