"""Run the local FastAPI application."""

import asyncio
import sys

import uvicorn

from core.config import settings


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=settings.DEV)
