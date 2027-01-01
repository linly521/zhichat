# 智聊 (ZhiChat)

English · [中文](README_zh.md)

An internal knowledge assistant built on LangGraph, FastAPI, Next.js and Chroma: employee/department lookups, handbook search with page-level citations, and a supervisor that routes questions to mathematics, programming and general specialists.

## Features

- **Multi-agent routing** — a supervisor dispatches to math, coding and general assistants
- **OA data access** — create, read, update and delete employees and departments
- **Cited handbook search** — answers cite the source PDF page; empty results are stated explicitly
- **Hybrid retrieval with reranking** — vector plus BM25 recall, a relevance gate and `gte-rerank-v2` reranking hand the model only the four best passages with their page context, see [Hybrid retrieval and reranking](#hybrid-retrieval-and-reranking)
- **Persistent conversations** — browser keeps the session list, the server keeps model context in SQLite, so chats resume after a restart
- **Redesigned chat** — indigo/cyan three-column layout, light/dark themes, mobile conversation drawer, highlighted Markdown code with copying and expandable source cards
- **Assistant switching** — choose general, math, coding or knowledge assistants directly; existing supervisor conversations remain supported
- **Knowledge space** — upload PDF/TXT/Markdown files, inspect indexing, test retrieval and browse employees/departments from the desktop panel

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

The vector index is not shipped: `chroma_db/` is git-ignored, so the first run builds it by importing the handbook or uploading a document from the Knowledge space.

One agent/thread accepts a single generation at a time; overlapping requests return 409. Switching conversations cancels the current stream. Deleting a session removes both the server context and the browser history.

Stop, copy and regenerate the final assistant reply from the chat. Regeneration reuses the last human turn; unfinished tool work returns a conflict and preserves the previous reply. When browser storage is blocked or full, the app falls back to memory; new records from that visit are lost on refresh or close.

## Handbook import

Import and search must use the same embedding model; different models need separate `CHROMA_PATH` directories and a re-import.

```powershell
cd backend
uv run --frozen python -E tests/rag/importRag.py
uv run --frozen python -E tests/rag/queryChroma.py "vacation"
```

The default PDF is `backend/resource/EmployeeHandbook.pdf`; an optional path argument selects another one. Chunks are deduplicated by source file, page and normalized text, so re-importing the same content adds nothing.

The desktop Knowledge space accepts uploads up to 10 MB (UTF-8 text). PDF parsing extracts text without OCR. Uploaded source files are not saved; their indexed chunks are retained. Source cards match citations to retrieved excerpts and indicate when an excerpt is unavailable.

Knowledge APIs: `GET /knowledge/documents`, `POST /knowledge/upload` (multipart `file`) and `POST /knowledge/search` (JSON `query`, `limit`). Empty library listing works without embedding credentials; importing and searching require the configured embedding service.

## Hybrid retrieval and reranking

Handbook search no longer runs a single vector query. It now goes: dual recall → merge and deduplicate → relevance gate → rerank → context stitching.

| Step | What happens | Setting |
| --- | --- | --- |
| 1. Vector recall | Top 10 by cosine similarity; similarity is computed from normalized embeddings instead of the collection's distance space | `RETRIEVAL_VECTOR_K` |
| 2. Keyword recall | `rank_bm25` indexes every chunk and returns its top 10, rebuilding when the collection size changes | `RETRIEVAL_BM25_K` |
| 3. Merge | Results are joined by chunk id, duplicates collapse into one entry keeping both scores | — |
| 4. Relevance gate | Every candidate, including BM25-only hits, must reach the cosine threshold against the query; BM25-only chunks are embedded in one batch. If nothing survives, the tool answers "not found" instead of inventing policy | `RETRIEVAL_MIN_SIMILARITY` |
| 5. Rerank | Bailian `gte-rerank-v2` scores the stitched passage of each candidate and keeps the top 4; a missing key, network error or bad payload falls back to RRF ordering with a warning | `RETRIEVAL_FINAL_K`, `RERANK_MODEL`, `RERANK_ENABLED`, `RERANK_TIMEOUT_SECONDS` |
| 6. Context stitching | The index stores 100-character slices, so a sentence is often cut in half; same-page neighbours are stitched into each returned passage while the citation page stays the hit's page. Overlapping stitches collapse to one passage by word-set overlap | `RETRIEVAL_CONTEXT_NEIGHBORS` |

Code lives in `backend/app/ai/rag/hybrid_retrieval.py`; the `search_handbook` tool and `POST /knowledge/search` share it. Blocking index reads and HTTP calls run through `asyncio.to_thread`, so the event loop stays free.

### Comparison (10 questions, real index and real models)

Baseline is the pre-change vector-only path, `asimilarity_search(query, k=6)`, with no keyword recall and no relevance check. Metrics:

- **Evidence** — a required evidence substring appears in a returned passage, i.e. the answer text was retrieved
- **Page** — a returned passage sits on the answer page, i.e. the citation is correct
- **Precision** — share of returned passages that sit on the answer page, i.e. how much noise is returned

| # | Question | Evidence before | Page before | Precision before | Evidence after | Page after | Precision after | Passages after |
| --- | --- | --- | --- | ---: | --- | --- | ---: | ---: |
| 1 | 同事的直系亲属去世，公司给几天带薪丧假？ | hit | hit | 33% | hit | hit | 50% | 2 |
| 2 | 我被抽去做陪审员，那段时间工资怎么算、最多几天？ | hit | hit | 33% | hit | hit | 50% | 4 |
| 3 | 加班费是几倍工资？周日加班呢？ | hit | hit | 33% | hit | hit | 67% | 3 |
| 4 | 全职员工第三年能休几天年假？ | hit | hit | 67% | hit | hit | 100% | 2 |
| 5 | 病假每月能攒多少，最多能累积多少？ | hit | hit | 67% | hit | hit | 100% | 4 |
| 6 | 参加退休计划有什么年龄和工龄要求？ | miss | hit | 67% | hit | hit | 67% | 3 |
| 7 | How are Election Day poll workers paid? | hit | hit | 100% | hit | hit | 100% | 4 |
| 8 | Is there a tax deferred annuity plan via payroll deduction? | hit | hit | 50% | hit | hit | 67% | 3 |
| 9 | 辞职要提前多久给书面通知？ | hit | hit | 50% | hit | hit | 67% | 3 |
| 10 | 人事档案里存些什么，谁能查？ | hit | hit | 50% | hit | hit | 75% | 4 |
| Total | 10 questions | 9/10 | 10/10 | 55% | 10/10 | 10/10 | 74% | avg 3.2 |

Evidence hit rate per stage shows where the gain comes from:

| Stage | Evidence hit | Note |
| --- | ---: | --- |
| Vector top 6 (before) | 9/10 | Single vector path, no relevance check |
| Vector top 4 (same budget) | 9/10 | Only the count changes, so the difference is not about budget |
| Hybrid pool (vector 10 + BM25 10, deduplicated) | 10/10 | Question 6's answer chunk ranked outside the vector top 6 and was recovered by keyword recall |
| After the relevance gate | 10/10 | These candidates all cleared the threshold, nothing was dropped |
| `gte-rerank-v2` top 4 | 10/10 | Reranking scores the stitched passage; feeding it bare 100-character slices drops to 8/10 |
| Reranked plus same-page stitching | 10/10 | What the model actually receives; the answer is no longer half a sentence |

Known limits, stated honestly:

- With an English handbook and Chinese questions, cosine and rerank scores separate poorly: off-topic questions such as "公司食堂几点开饭？" still peak at 0.58–0.64 and get returned. The 0.35 threshold is deliberately conservative to avoid losing real answers. Reliable refusal needs query translation, a Chinese index, or the model declining when no passage answers the question. All three off-topic probes still return passages after the change (0/3 refused), but four passages instead of six irrelevant ones.
- 100-character slices are coarse; `RETRIEVAL_CONTEXT_NEIGHBORS` only repairs context. Re-chunking at 300–400 characters and rebuilding the index should raise both evidence hit rate and precision.
- Near-duplicate collapsing makes the passage count vary between 2 and 4 (3.2 on average) instead of a fixed six: the same paragraph is never repeated just to fill a slot.
- BM25 cannot match Chinese queries against English text, so the vector path carries cross-lingual recall today.

Reproduce:

```powershell
cd backend
uv run --frozen python -X utf8 -E tests/rag/eval_retrieval.py
```

The script only reads the existing index and prints to stdout; reranking failures log a warning and the run continues.

## Tool-call validation with retry

The three read-only tools (employee lookup, department lookup, handbook search) validate their arguments with strict pydantic models **before** touching the database. A validation failure is not raised: it is returned as a structured tool result so the model can correct itself, with a hard cap so it cannot loop.

| Step | What happens | Where |
| --- | --- | --- |
| 1. Argument schema | One strict model per tool: `user_name` 1–50 chars, `employee_no` matching `^[A-Za-z0-9_-]{1,50}$`, `employee_id` a positive integer (bools and floats rejected, digit strings accepted), `email` an email address, `query` 1–500 chars; unknown fields rejected | `backend/app/ai/tools/validation.py` |
| 2. Validation gate | `args_schema` stays permissive on purpose and the strict model runs inside the tool body, so a `ValidationError` never kills `ToolNode`; it becomes a normal tool message | `oa_tools.py::_validate_call` |
| 3. Readable errors | Each field error states expectation, received value and next step, e.g. `参数 employee_id 格式错误：期望正整数（如 12），你传入的是 "abc"。请修正后重试。` | `validation.py::validate_args` |
| 4. Retry cap | At most 2 consecutive format errors per `thread_id` + tool; the third call returns `retry: false` plus "ask the user for accurate details" and the model stops guessing | `retry.py::ToolRetryTracker` |
| 5. Error classes | `invalid_arguments` (retryable) / `not_found` and other business misses (final answer, no retry) / `system_error` (final, redacted, no exception text or paths) | `oa_tools.py::_employee_call` |
| 6. Logs and metrics | Counters `total / success / format_error / business_miss / system_error / retry / retry_exhausted` plus per-field error counts; logs carry only the exception class name and a 60-char escaped argument preview. `app/main.py` sets the root logger to INFO, so a running service prints `tool_call tool=get_user_department outcome=success retries=0` | `metrics.py` |
| 7. Employee field checks | Write API now validates `birth_date`/`entry_date` (real calendar dates, `YYYY/MM/DD` normalised to `YYYY-MM-DD`), `phone` (`^\+?[0-9][0-9\- ]{5,19}$`) and `email`; column types stay `str` so existing SQLite data is untouched | `api/schema/personnel.py::EmployeeFieldRules` |

A full failure-then-correction trace through the real agent graph (scripted model, see `docs/tool-validation-demo.png` and `docs/tool-validation-demo.md`):

```
[model -> tool] get_user_info {'user_name': 'jack', 'employee_id': 'abc'}
[tool -> model] {"status": "invalid_arguments", "error": "参数 employee_id 格式错误：期望正整数（如 12），你传入的是 \"abc\"。请修正后重试。", ...}
[model -> tool] get_user_info {'user_name': 'jack', 'employee_id': 1}
[tool -> model] {"name": "jack", "employee_no": "1", ..., "status": "ok", "employee_status": 2}
```

After three consecutive failures the tool stops cooperating and asks for human input (`retry: false`), and no database query is issued.

| Scenario | Result |
| --- | --- |
| `employee_id="abc"`, then `employee_id=1` | Structured error, one retry, then a successful lookup |
| Three consecutive bad calls | Third call returns `retry_exhausted`, no database access |
| Unknown employee | `status=not_found`, retry counter untouched, honest answer |
| Injected database failure | `status=system_error`, friendly text, exception detail never leaks |
| Tests | 32 new cases in `backend/tests/test_tool_validation.py`; full suite 102 tests green |

Reproduce:

```powershell
cd backend
uv run --frozen python -X utf8 -E tests/tool_validation_demo.py
uv run --frozen python -E -m unittest discover -s tests -p "test_*.py"
```

Trade-offs worth noting:

- The original tools had no date or phone arguments, so date/phone checks live on the employee **write** schema (column types unchanged); the read tools gained `employee_id` and `email` locators, with `EmployeeRepository.get_employee_by_email` added. Every supplied identifier must describe the same employee, otherwise the call is a `not_found`.
- Call outcome is reported as `status` (`ok / not_found / invalid_arguments / system_error`) and the employee's own personnel status moved to `employee_status`; the system prompt was updated accordingly.
- Retry counters are process-local, keyed by `thread_id` + tool (`ToolRetryTracker`), and reset on restart — no Redis, which is enough for a single-node deployment.
- Handbook recall for unrelated questions is still the open issue from the previous feature (Chinese query, English handbook); this change does not address it.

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
