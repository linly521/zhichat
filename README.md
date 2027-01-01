# 智聊 (ZhiChat)

English · [中文](README_zh.md)

An internal knowledge assistant built on LangGraph, FastAPI, Next.js and Chroma: employee/department lookups, handbook search with page-level citations, and a supervisor that routes questions to mathematics, programming and general specialists.

## Interface

<p align="center">
  <img src="docs/screenshot-light.png" alt="ZhiChat home in light mode" width="49%" />
  <img src="docs/screenshot-dark.png" alt="ZhiChat home in dark mode" width="49%" />
</p>

<p align="center">Left: light theme · Right: dark theme (1440×900, three-column layout with the knowledge panel, handbook indexed into 234 chunks)</p>

## Architecture

![ZhiChat architecture: front end, back end and model/storage columns with the eight-step data flow](docs/architecture.png)

The three columns are ① front end (Next.js), ② back end (FastAPI + LangGraph) and ③ models and storage. The numbered arrows trace one complete question:

1. Browser sends `POST /chat/stream` (SSE)
2. `prepare_memory` assembles system prompt + memory block + history for `qwen-plus`
3. Tokens stream back, optionally with tool calls
4. Tool call reads employee / department data
5. Handbook search: vector top10 + BM25 top10 → dedupe → cosine gate 0.35 → `gte-rerank-v2` top4 → join adjacent chunks from the same page
6. Answer streams to the UI with page-level citation cards
7. `remember` extracts stable facts into long-term memory
8. Conversation summary and state are written to the SQLite checkpoint

The source of the diagram is [architecture.html](docs/architecture.html) (inline SVG); edit it and re-render after changing wording or arrows.

## Features

- **Multi-agent routing** — a supervisor dispatches to math, coding and general assistants
- **OA data access** — create, read, update and delete employees and departments
- **Cited handbook search** — handbook questions are retrieved before the model runs, refused when nothing matches, and every `[file, page N]` in the answer is verified server-side, see [Grounded answers](#grounded-answers-forced-retrieval-refusal-citation-check)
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
| 6. Context stitching | The index is split into 350-character slices (50 overlap), so a sentence can still cross a boundary; same-page neighbours are stitched into each returned passage while the citation page stays the hit's page. Overlapping stitches collapse to one passage by word-set overlap | `RETRIEVAL_CONTEXT_NEIGHBORS` |
| 7. Splitting config | Chunk size and overlap are settings; import and rebuild share one splitter, so changing the setting plus a rebuild changes the granularity | `HANDBOOK_CHUNK_SIZE`, `HANDBOOK_CHUNK_OVERLAP` |

Code lives in `backend/app/ai/rag/hybrid_retrieval.py` and `backend/app/ai/rag/handbook_chunking.py`; the `search_handbook` tool and `POST /knowledge/search` share it. Blocking index reads and HTTP calls run through `asyncio.to_thread`, so the event loop stays free.

### Comparison (10 questions, real index and real models)

Baseline is the pre-change vector-only path, `asimilarity_search(query, k=6)`, with no keyword recall and no relevance check. Metrics:

- **Evidence** — a required evidence substring appears in a returned passage, i.e. the answer text was retrieved
- **Page** — a returned passage sits on the answer page, i.e. the citation is correct
- **Precision** — share of returned passages that sit on the answer page, i.e. how much noise is returned

Measured on the **current 350-character index** (234 chunks):

| # | Question | Evidence before | Page before | Precision before | Evidence after | Page after | Precision after | Passages after |
| --- | --- | --- | --- | ---: | --- | --- | ---: | ---: |
| 1 | 同事的直系亲属去世，公司给几天带薪丧假？ | hit | hit | 33% | hit | hit | 50% | 2 |
| 2 | 我被抽去做陪审员，那段时间工资怎么算、最多几天？ | hit | hit | 17% | hit | hit | 25% | 4 |
| 3 | 加班费是几倍工资？周日加班呢？ | hit | hit | 50% | hit | hit | 75% | 4 |
| 4 | 全职员工第三年能休几天年假？ | hit | hit | 33% | hit | hit | 33% | 3 |
| 5 | 病假每月能攒多少，最多能累积多少？ | hit | hit | 67% | hit | hit | 75% | 4 |
| 6 | 参加退休计划有什么年龄和工龄要求？ | hit | hit | 50% | hit | hit | 50% | 2 |
| 7 | How are Election Day poll workers paid? | hit | hit | 67% | hit | hit | 100% | 2 |
| 8 | Is there a tax deferred annuity plan via payroll deduction? | hit | hit | 17% | hit | hit | 50% | 2 |
| 9 | 辞职要提前多久给书面通知？ | hit | hit | 17% | hit | hit | 25% | 4 |
| 10 | 人事档案里存些什么，谁能查？ | hit | hit | 50% | hit | hit | 100% | 4 |
| Total | 10 questions | 10/10 | 10/10 | 40% | 10/10 | 10/10 | 58% | avg 3.1 |

Evidence hit rate per stage shows where the gain comes from:

| Stage | Evidence hit | Note |
| --- | ---: | --- |
| Vector top 6 (before) | 10/10 | Single vector path, no relevance check |
| Vector top 4 (same budget) | 10/10 | Only the count changes, so the difference is not about budget |
| Hybrid pool (vector 10 + BM25 10, deduplicated) | 10/10 | Chinese queries against English text rarely let BM25 into the pool, so it is basically the vector top 10 |
| After the relevance gate | 10/10 | These candidates all cleared the threshold, nothing was dropped |
| `gte-rerank-v2` top 4 | 10/10 | Reranking scores the stitched passage |
| Reranked plus same-page stitching | 10/10 | What the model actually receives; the answer is no longer half a sentence |

### Chunk granularity: 100 → 350 characters

Same script, same questions, real models; only the index granularity changes:

| Metric | 100-char slices (previous) | 350-char slices (now) |
| --- | ---: | ---: |
| Index chunks | 875 | 234 |
| Vector top 6 evidence | 9/10 | 10/10 |
| Hybrid plus rerank evidence | 10/10 | 10/10 |
| Page hit | 10/10 | 10/10 |
| Mean page precision (per returned passage) | 74% | 58% |
| Mean passages per question | 3.2 | 3.1 |
| Characters of context per question | 717 | 2232 |
| Peak cosine on off-topic questions | 0.58–0.64 | 0.48–0.60 |

Reading it without spin: bigger slices put the answer text of all 10 questions inside the plain vector top 6 (9/10 before) and shrink the index to 27% of its old size; the price is longer passages, so the passage-level precision metric drops from 74% to 58% and the context per question grows from 717 to 2232 characters. Evidence and page hits are unchanged — "can it answer" did not change, "how much text is fed in" did.

One tunable measured along the way: at 350 characters a slice is already a full sentence, so same-page stitching doubles the prose. Setting `RETRIEVAL_CONTEXT_NEIGHBORS` to 0 brings the context down to 1171 characters (4.0 passages) with the rerank stage still at 10/10. The default was left untouched this round; it stays available as a switch.

Known limits, stated honestly:

- With an English handbook and Chinese questions, cosine and rerank scores separate poorly: off-topic questions such as "公司食堂几点开饭？" still peak at 0.48–0.60 and get returned. The 0.35 threshold is deliberately conservative to avoid losing real answers. Reliable refusal needs query translation, a Chinese index, or the model declining when no passage answers the question. All three off-topic probes still return passages after the change (0/3 refused), but four passages instead of six irrelevant ones.
- Bigger slices raise recall density but lower the passage-level precision metric and enlarge each answer's context; the trade-off is in the table above, and the granularity can be switched by changing the setting and rebuilding.
- Near-duplicate collapsing makes the passage count vary between 2 and 4 (3.1 on average) instead of a fixed six: the same paragraph is never repeated just to fill a slot.
- BM25 cannot match Chinese queries against English text, so the vector path carries cross-lingual recall today.

Reproduce (rebuild, then evaluate):

```powershell
cd backend
uv run --frozen python -X utf8 -E tests/rag/rebuild_index.py
uv run --frozen python -X utf8 -E tests/rag/eval_retrieval.py
```

The rebuild script splits the PDF, confirms the embedding provider works, then replaces the collection and prints the new chunk count. The evaluation script only reads the existing index and prints to stdout; reranking failures log a warning and the run continues. This run's raw output is kept in `docs/eval-350.txt`.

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

## Layered memory (working window, summary, long-term)

Every call used to ship the whole history: cost grows with the conversation and eventually hits the context limit. It is now three layers, each with one job, plus a write gate.

| Layer | Holds | Lives in | How it works |
| --- | --- | --- | --- |
| Working memory | The last 10 turns verbatim | LangGraph checkpoint | The `prepare_memory` entry node cuts at `MEMORY_WINDOW_TURNS` and removes the older messages from graph state via `RemoveMessage` |
| Conversation summary | Earlier turns compressed into "user goal / confirmed facts / open questions" | SQLite `conversation_summary` | Triggered when turns exceed the window or the character estimate exceeds `MEMORY_CONTEXT_CHAR_BUDGET`; the new summary is merged with the old one, `covered_messages` tracks how much it covers |
| Long-term memory | Stable facts across sessions: name, preferences, long-term goals | SQLite `long_term_memory` | The `remember` node extracts after each answer; on conflict the old row is marked `superseded` with `superseded_by` pointing at the new one, **never deleted** |

Injection: `prepare_memory` loads the summary plus every active memory and `build_memory_block` renders a block capped at `MEMORY_BLOCK_CHAR_BUDGET` (1500 chars), summary first, older memory lines dropped first. `call_model` appends it to the system prompt together with one line saying the block may be stale and the user's current words win.

Write gating and anti-pollution, four gates in order:

1. **Cue filter first** — no "记住 / 记一下 / 别忘 / 记得" or "我叫 / 我偏好 / 我习惯 / 默认" in the message and the extractor is never called at all (cheap and fast, `extraction.should_consider`).
2. **The model only extracts** — the prompt allows names, preferences, long-term goals and stable identity facts, forbids chit-chat and "today / this time / tomorrow", and demands a verbatim `quote`.
3. **Quote must be a real substring** — if `content` or `quote` cannot be found in what the user actually typed, the whole fact is dropped, so nothing the model merely inferred reaches the table.
4. **Explicit-store fallback** — when the user says "记住…" and extraction yields nothing usable, the original sentence is stored as a `note` keyed "用户要求记住", never an invented fact.

Memory is inspectable and deletable (API only this round, no frontend entry):

| Endpoint | Purpose |
| --- | --- |
| `GET /memory?status=active|superseded|all` | List memories with `id / kind / key / content / quote / status / superseded_by / created_at` |
| `DELETE /memory/{id}` | Delete one memory, 404 when missing |
| `GET /memory/summary?thread_id=…&agent_id=…` | Read a thread's summary and covered count |
| `DELETE /memory/summary` | Drop a thread's summary (deleting a thread does this in the same transaction) |

Settings (`backend/app/core/config.py`, all overridable via `.env`):

| Variable | Default | Meaning |
| --- | --- | --- |
| `MEMORY_ENABLED` | `true` | Master switch; off means no trimming, no writes, no injection |
| `MEMORY_WINDOW_TURNS` | `10` | Turns kept verbatim |
| `MEMORY_CONTEXT_CHAR_BUDGET` | `6000` | Character budget that triggers early compression |
| `MEMORY_BLOCK_CHAR_BUDGET` | `1500` | Cap for the injected block |
| `MEMORY_MAX_FACTS` | `3` | Facts written per turn |
| `MEMORY_SUMMARY_MODEL` | `None` | Dedicated model for summary and extraction, falls back to the chat model |

End-to-end demo through the real agent graph, with only the chat, summary and extraction models scripted — offline and free, full transcript in `docs/layered-memory-demo.md`:

```
turn 3: kept ['第2轮…', '第3轮…'] covered=2
turn 5: kept ['第4轮…', '第5轮…'] covered=6
[turn 5] block: 【本次会话早期对话摘要】 | 用户目标：确认年假天数 | …
case 2: after 30 turns only 2 turns stay, summary covers 56 messages and still holds turn 1
case 3: thread A says "记住我叫张三" → new thread B gets "- 名字：张三" in its system prompt
case 4: "我偏好英文" supersedes 中文 (status=superseded, superseded_by=3); only 英文 is injected
case 5: "我今天下午请假" has no cue so nothing is extracted; an inferred fact is dropped, only the note survives
case 6: MEMORY_ENABLED=false → all 4 turns kept, no summary row, no memory block
```

Test results:

| Scenario | Result |
| --- | --- |
| Window trimming plus summary injection | Last 2 turns kept, summary covers early messages and reaches the system prompt |
| 30-turn conversation, early content asked again | Summary covers 56 messages, includes the turn-1 sentence, context holds 2 turns |
| Recalling a name in a new thread | Answered from long-term memory, source thread recorded |
| Conflicting memory | New value active, old one superseded and pointing at the new id, only the new value injected |
| Temporary information | No row written |
| Model inference | Dropped when the quote is not in the user's words; only the explicit sentence is kept |
| `MEMORY_ENABLED=false` | No trimming, no writes, no injection |
| Summary failure (empty reply) | Warning logged, compression skipped, conversation completes with history intact |
| Tests | 15 cases in `backend/tests/test_memory_core.py` plus 8 in `LayeredMemoryRegressions` (`test_regressions.py`); full suite 125 tests green |

Reproduce:

```powershell
cd backend
uv run --frozen python -X utf8 -E tests/memory_demo.py
uv run --frozen python -X utf8 -E -m unittest discover -s tests -p "test_*.py"
```

Trade-offs worth noting:

- A compression cut must land on a `HumanMessage`, the dropped prefix must not end with an `AIMessage` carrying `tool_calls`, and every dropped message must have an id; if any check fails the turn is not compressed. Spending a few extra tokens beats leaving a tool call without its result in history.
- Summary and extraction are one extra model call each; `MEMORY_SUMMARY_MODEL` can point at a cheaper model, and `should_consider` means ordinary chit-chat turns cost nothing.
- Conflicts are detected by `key`, which the model generates, so the same fact phrased differently ("偏好:语言" vs "语言偏好") becomes two rows. Injection sorts newest first and the prompt says the current statement wins; there is no semantic merge.
- The summary table is one row per `thread_key` (`agent_id:thread_id`) and is deleted with the thread; long-term memory is shared across threads and is not touched when a thread is deleted — remove it explicitly through the API.
- The block is cut with `[:char_budget]`, so in theory it could split a line; at the 1500-character budget normal content never reaches that point.

## Grounded answers (forced retrieval, refusal, citation check)

The assistant used to leave tool use entirely to the model, and in practice the model skipped retrieval and answered from its own memory: asked how many paid days of bereavement leave the company grants (the handbook says five days, page 17), it answered "3 days, article 3.2.1, P24" and rendered no citation cards at all. Grounding is now a deterministic part of the graph rather than a hope in the prompt:

1. **Retrieval first** — a new `ground` node runs before the model. Handbook-topic questions (keyword heuristic over 45 leave, expense, attendance and insurance terms) go straight through `aretrieve_handbook`, and the passages are written into state as a synthetic `search_handbook` tool call plus result, so the UI still shows the processing trace and citation cards while the model has real passages in front of it.
2. **Refuse without evidence** — when retrieval is empty the prompt switches to "only say the handbook has nothing", asking for a better keyword or an HR follow-up, and forbids filling in policy detail from memory.
3. **Citation check with fallback** — a `verify` node parses `[file, page N]` labels and matches every pair against the evidence set; an unknown page or filename, or evidence with no citation at all, triggers up to `GROUNDING_MAX_RETRY` rewrites (tagged `skip_stream` so no extra tokens reach the streamed answer), and after that a fallback answer built only from real excerpts. The corrected answer reuses the original message id, so the UI replaces the bubble instead of appending another one.
4. **No citations on "not found"** — a statement that the handbook lacks something makes no factual claim, so source labels are stripped there instead of producing "the handbook has no such rule [page 17]".

Measured with the 350-character index, `qwen-plus` and `gte-rerank-v2`:

| Question | Answer | Citation | Result |
| --- | --- | --- | --- |
| 直系亲属去世，公司给几天带薪丧假？ | 5 days of paid bereavement leave | EmployeeHandbook.pdf page 17 (answer) | matches the handbook |
| 全职员工第三年能休几天年假？ | 15 days (three weeks) | EmployeeHandbook.pdf page 15 (answer) | matches the handbook |
| 产假有多少天？ | no provision for maternity leave days found | none | refuses instead of inventing |
| 公司年会抽奖规则是什么？ | not found in the handbook, asks where the rule is published | none | refuses instead of inventing |

Switches: `GROUNDING_ENABLED` (on by default), `GROUNDING_MAX_RETRY`, `GROUNDING_MIN_EVIDENCE`. Turning it off restores the old "model decides whether to call tools" behaviour.

## Tests

Regression tests use temporary databases and local fake models, with no paid service calls. The suite currently holds **181 tests**: 13 cover chunking config and index rebuild (`tests/test_handbook_chunking.py`, `test_handbook_index_reset.py`, `test_handbook_rebuild.py`) and 43 cover grounding (`tests/test_grounding.py`, `test_grounding_graph.py`).

```powershell
cd backend
uv run --frozen python -E -m unittest discover -s tests -p "test_*.py" -v

cd ../frontend
pnpm test
pnpm exec tsc --noEmit
```

## Notes

This project ships without account authentication and binds to localhost by default. Configure authentication and access control before exposing it.
