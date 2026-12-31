# 智聊 (ZhiChat)

English · [中文](README_zh.md)

An internal knowledge assistant built on LangGraph, FastAPI, Next.js and Chroma: employee/department lookups, handbook search with page-level citations, and a supervisor that routes questions to mathematics, programming and general specialists.

## Features

- **Multi-agent routing** — a supervisor dispatches to math, coding and general assistants
- **OA data access** — create, read, update and delete employees and departments
- **Cited handbook search** — answers cite the source PDF page; empty results are stated explicitly
- **Persistent conversations** — browser keeps the session list, the server keeps model context in SQLite, so chats resume after a restart

## Quick start

Requires Python 3.13, uv, Node.js and pnpm.

```powershell
cd backend
uv sync --frozen
Copy-Item .env.example .env   # skip if .env exists

cd ../frontend
pnpm install --frozen-lockfile
```

Fill in your model settings in `backend/.env`. Defaults are Alibaba Cloud Bailian `qwen-plus` and `text-embedding-v3`, which require `DASHSCOPE_API_KEY`. OpenAI, DeepSeek and Ollama are supported too — see [.env.example](backend/.env.example). The service starts without credentials; chat and search need the selected model service. `DEFAULT_MODEL=fake` is for local demos only.

On Windows, double-click `启动.bat`, then open:

- Frontend: http://127.0.0.1:3000
- API docs: http://127.0.0.1:8000/docs

`停止.bat` stops only the processes recorded and verified in `.run/services.json`; it will not kill unrelated processes. Logs are in `logs/`.

Manual start:

```powershell
cd backend
uv run --frozen python -E app/run_server.py

# separate terminal
cd frontend
pnpm dev
```

The frontend calls `http://localhost:8000` by default; override it with `NEXT_PUBLIC_API_BASE_URL` in `frontend/.env.local`.

## Data and storage

Relative database, vector store and checkpoint paths resolve against `backend/` regardless of the launch directory. Defaults are `resource/database.db`, `resource/chroma_db` and `resource/chat_checkpoints.sqlite3`.

One agent/thread accepts a single generation at a time; overlapping requests return 409. Switching conversations cancels the current stream. Deleting a session removes both the server context and the browser history.

## Handbook import

Import and search must use the same embedding model; different models need separate `CHROMA_PATH` directories and a re-import.

```powershell
cd backend
uv run --frozen python -E tests/rag/importRag.py
uv run --frozen python -E tests/rag/queryChroma.py "vacation"
```

The default PDF is `backend/resource/EmployeeHandbook.pdf`; an optional path argument selects another one. Chunks are deduplicated by source file, page and normalized text, so re-importing the same content adds nothing.

## Tests

Regression tests use temporary databases and local fake models, with no paid service calls.

```powershell
cd backend
uv run --frozen python -E -m unittest discover -s tests -p "test_*.py" -v

cd ../frontend
pnpm test
pnpm exec tsc --noEmit
```

## Notes

This project ships without account authentication and binds to localhost by default. Configure authentication and access control before exposing it.
