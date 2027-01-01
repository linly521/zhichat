from contextlib import asynccontextmanager
import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from ai.agent.agents import AgentRegistry
from api.chat_routes import chat_router
from api.department_routers import department_router
from api.employee_routers import employee_router
from api.knowledge_routes import knowledge_router
from api.memory_routes import memory_router
from core.config import settings
from db.database import async_engine, create_db_and_tables
from db.repository.integrity import PersonnelIntegrityError

logger = logging.getLogger(__name__)
# Tool-call metrics are logged at INFO; make sure they reach stderr when the app runs.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    database = make_url(settings.DATABASE_URL)
    if database.get_backend_name() == "sqlite" and database.database not in (None, ":memory:"):
        from pathlib import Path
        Path(database.database).parent.mkdir(parents=True, exist_ok=True)
    await create_db_and_tables()
    settings.CHECKPOINT_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(settings.CHECKPOINT_PATH)) as saver:
        # The first read initializes the official saver's tables.
        await saver.aget_tuple({"configurable": {"thread_id": "__initialization__"}})
        app.state.agents = AgentRegistry(saver)
        try:
            yield
        finally:
            app.state.agents.graphs.clear()
            await async_engine.dispose()


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.CORS_ORIGINS.split(",") if origin.strip()],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(IntegrityError)
async def integrity_error(request: Request, exc: IntegrityError):
    return JSONResponse(status_code=409, content={"detail": "A record with these identifiers already exists or violates a database constraint."})


@app.exception_handler(PersonnelIntegrityError)
async def personnel_integrity_error(request: Request, exc: PersonnelIntegrityError):
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.get("/health")
async def health():
    return {"status": "ok"}


app.include_router(department_router)
app.include_router(chat_router)
app.include_router(employee_router)
app.include_router(knowledge_router)
app.include_router(memory_router)
