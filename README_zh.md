# 智聊 (ZhiChat)

[English](README.md) · 中文

面向企业内部的智能问答助手，基于 LangGraph、FastAPI、Next.js 与 Chroma：支持员工/部门信息查询、带页码引用的员工手册检索，并由监督者智能体统一调度数学、编程与通用对话专家。

## 界面

<p align="center">
  <img src="docs/screenshot-light.png" alt="智聊浅色模式首页" width="49%" />
  <img src="docs/screenshot-dark.png" alt="智聊深色模式首页" width="49%" />
</p>

<p align="center">左：浅色模式　右：深色模式（1440×900，三栏布局与右侧知识空间，手册已索引 234 个片段）</p>

## 架构

![智聊架构图：前端、后端与模型/存储三栏及 8 步数据流](docs/architecture.png)

三栏分别是 ① 前端 Next.js、② 后端 FastAPI + LangGraph、③ 模型与存储，图上的编号箭头即一次问答的完整数据流：

1. 浏览器 `POST /chat/stream`（SSE）
2. `prepare_memory` 拼装系统提示词 + 记忆块 + 历史，交给 `qwen-plus`
3. token 流式回传，可带工具调用
4. 需要时调用员工 / 部门数据
5. 手册检索：向量 top10 + BM25 top10 → 去重 → 余弦阈值 0.35 → `gte-rerank-v2` 取 top4 → 同页相邻片段拼接
6. 答案逐字回流前端，引用卡片带页码
7. `remember` 抽取稳定事实写入长期记忆
8. 会话摘要与状态写入 SQLite checkpoint

图源是同目录的 [architecture.html](docs/architecture.html)（内嵌 SVG），改文字或箭头后重新渲染即可。

## 功能

- **多智能体协作** —— 监督者按问题类型分派给数学、编程、通用专家
- **OA 数据查询** —— 员工与部门信息的新增、查询、更新、删除
- **带引用的手册检索** —— 制度类问题先强制检索、检索不到就拒答，答案的 `[文件名，第N页]` 由后端逐条校验，见[亮点四](#亮点四引用接地强制检索--无证据拒答--页码校验)
- **混合检索 + 重排序** —— 向量与 BM25 双路召回、相似度过滤、`gte-rerank-v2` 精排，只把最相关的 4 段（含同页上下文）交给模型，见[亮点一](#亮点一混合检索--重排序)
- **会话持久化** —— 浏览器保存会话列表，服务端用 SQLite 保存上下文，重启后可续聊
- **全新聊天界面** —— 靛蓝与青色三栏布局、浅色/深色切换、移动端会话抽屉、Markdown 代码高亮与复制、可展开的来源卡片
- **助手切换** —— 可直接选择通用助手、数学专家、编程专家、知识助手；旧版监督者会话继续兼容
- **知识空间** —— 在右侧上传 PDF/TXT/Markdown、查看索引状态、测试检索，并查询员工与部门数据

## 快速开始

需要 Python 3.13、uv、Node.js 和 pnpm。

```powershell
cd backend
uv sync --frozen
Copy-Item .env.example .env   # 已有 .env 时跳过

cd ../frontend
pnpm install --frozen-lockfile
```

在 `backend/.env` 中填入自己的模型配置。默认使用阿里云百炼 `qwen-plus` 与 `text-embedding-v3`，需要 `DASHSCOPE_API_KEY`；也支持 OpenAI、DeepSeek、Ollama，见 [.env.example](backend/.env.example)。没有密钥时服务仍可启动，对话与检索需要相应模型服务。`DEFAULT_MODEL=fake` 仅供本地演示。

Windows 下双击 `启动.bat`，然后访问：

- 前端：http://127.0.0.1:3000
- API 文档：http://127.0.0.1:8000/docs

`停止.bat` 只停止 `.run/services.json` 中登记并核验过的本项目进程，不会误杀其他进程。日志位于 `logs/`。

手动启动：

```powershell
cd backend
uv run --frozen python -E app/run_server.py

# 另开终端
cd frontend
pnpm dev
```

前端默认请求 `http://localhost:8000`，可在 `frontend/.env.local` 中设置 `NEXT_PUBLIC_API_BASE_URL`。

## 数据与存储

数据库、向量库与 checkpoint 的相对路径均以 `backend/` 为基准，不受启动目录影响。默认分别为 `resource/database.db`、`resource/chroma_db`、`resource/chat_checkpoints.sqlite3`。

仓库不含向量库文件：`chroma_db/` 已在 `.gitignore` 中忽略，首次使用时导入员工手册或在「知识空间」上传文档，索引会在本机生成。

同一智能体的同一会话同时只接受一个生成请求，重叠请求返回 409。切换会话会取消当前流；删除会话会同时清除服务端上下文与浏览器记录。

支持停止生成、复制消息和重新生成末条助手回复。重新生成复用最后一次提问，不重复追加用户消息；尚未完成或等待工具的会话会拒绝重新生成并保留原回答。浏览器存储受限或空间不足时自动降级内存存储，此时关闭或刷新页面会丢失本次访问的新记录。

## 员工手册导入

导入与检索需使用同一向量模型；不同模型应使用独立的 `CHROMA_PATH` 并重新导入。

```powershell
cd backend
uv run --frozen python -E tests/rag/importRag.py
uv run --frozen python -E tests/rag/queryChroma.py "vacation"
```

默认 PDF 为 `backend/resource/EmployeeHandbook.pdf`，也可传入其他路径。按来源文件、页码与规范化文本去重，重复导入不会增加片段。

桌面右侧「知识空间」也可上传文件（最大 10 MB，文本需 UTF-8）。PDF 使用文本提取，不包含 OCR；扫描件需先转成可提取文字的 PDF。上传后保存索引片段，不保存上传原文件。检索结果可展开原文；助手回答中的引用与实际检索片段匹配，未提供片段时会明确标注。

知识库 API：`GET /knowledge/documents`、`POST /knowledge/upload`（multipart `file`）、`POST /knowledge/search`（JSON `query`、`limit`）。无向量模型密钥时仍可读取空知识库列表，导入与检索需正确配置向量模型。

## 亮点一：混合检索 + 重排序

手册检索不再是一条向量召回走到底，而是「双路召回 → 合并去重 → 相关性过滤 → 精排 → 上下文补全」。

| 步骤 | 做法 | 关键参数 |
| --- | --- | --- |
| 1. 向量召回 | Chroma 取余弦相似度前 10（相似度自行按归一化向量点积计算，不依赖集合的距离空间） | `RETRIEVAL_VECTOR_K` |
| 2. 关键词召回 | `rank_bm25` 对全部片段建 BM25 索引（随集合条数变化自动重建），取分数前 10 | `RETRIEVAL_BM25_K` |
| 3. 合并去重 | 按片段 id 合并两路结果，重复片段只保留一条并同时保留两路分数 | — |
| 4. 相关性过滤 | 所有候选（含只在 BM25 命中的）统一用与提问的余弦相似度判断，低于阈值丢弃；BM25-only 候选批量补算向量。全部被丢弃时工具直接返回「没找到」，不编答案 | `RETRIEVAL_MIN_SIMILARITY` |
| 5. 精排 | 百炼 `gte-rerank-v2` 对候选的「同页拼接上下文」打分，取前 4；无密钥、网络失败或返回异常时自动降级为 RRF 融合排序，只记 warning | `RETRIEVAL_FINAL_K`、`RERANK_MODEL`、`RERANK_ENABLED`、`RERANK_TIMEOUT_SECONDS` |
| 6. 上下文补全 | 索引按 350 字符切片（overlap 50），一句话仍可能跨段；把命中片段的同页相邻片段拼进来再交给模型，页码引用仍是命中片段所在页。相邻命中拼出来的是同一段话，按词集合重叠度收敛成一条，避免同一段话重复占位 | `RETRIEVAL_CONTEXT_NEIGHBORS` |
| 7. 切片配置 | 切片长度与重叠是配置项，导入与重建共用同一个 splitter，改完重建索引即可换粒度 | `HANDBOOK_CHUNK_SIZE`、`HANDBOOK_CHUNK_OVERLAP` |

代码位置：召回与精排在 `backend/app/ai/rag/hybrid_retrieval.py`，切片在 `backend/app/ai/rag/handbook_chunking.py`；`search_handbook` 工具与 `POST /knowledge/search` 共用这一入口。同步阻塞的向量库读写与 HTTP 请求都通过 `asyncio.to_thread` 抛到线程池，不阻塞事件循环。

### 对比测试（10 个问题，真实索引 + 真实模型）

基线 = 改动前的单路向量检索：`asimilarity_search(query, k=6)`，无关键词召回、无相关性判断。指标定义：

- **证据**：任一给定证据子串出现在返回片段内（忽略大小写、折叠空白），即答案原文被召回
- **页码**：任一返回片段属于答案所在页，即引用能对上
- **精度**：返回片段中落在答案页的比例，衡量无关片段占比

下表是**当前 350 字符切片**索引上的实测（索引 234 段）：

| # | 问题 | 改前证据 | 改前页码 | 改前精度 | 改后证据 | 改后页码 | 改后精度 | 改后条数 |
| --- | --- | --- | --- | ---: | --- | --- | ---: | ---: |
| 1 | 同事的直系亲属去世，公司给几天带薪丧假？ | 命中 | 命中 | 33% | 命中 | 命中 | 50% | 2 |
| 2 | 我被抽去做陪审员，那段时间工资怎么算、最多几天？ | 命中 | 命中 | 17% | 命中 | 命中 | 25% | 4 |
| 3 | 加班费是几倍工资？周日加班呢？ | 命中 | 命中 | 50% | 命中 | 命中 | 75% | 4 |
| 4 | 全职员工第三年能休几天年假？ | 命中 | 命中 | 33% | 命中 | 命中 | 33% | 3 |
| 5 | 病假每月能攒多少，最多能累积多少？ | 命中 | 命中 | 67% | 命中 | 命中 | 75% | 4 |
| 6 | 参加退休计划有什么年龄和工龄要求？ | 命中 | 命中 | 50% | 命中 | 命中 | 50% | 2 |
| 7 | How are Election Day poll workers paid? | 命中 | 命中 | 67% | 命中 | 命中 | 100% | 2 |
| 8 | Is there a tax deferred annuity plan via payroll deduction? | 命中 | 命中 | 17% | 命中 | 命中 | 50% | 2 |
| 9 | 辞职要提前多久给书面通知？ | 命中 | 命中 | 17% | 命中 | 命中 | 25% | 4 |
| 10 | 人事档案里存些什么，谁能查？ | 命中 | 命中 | 50% | 命中 | 命中 | 100% | 4 |
| 合计 | 10 个问题 | 10/10 | 10/10 | 40% | 10/10 | 10/10 | 58% | 平均 3.1 |

各阶段的证据命中率，用来确认收益来自哪一步：

| 阶段 | 证据命中 | 说明 |
| --- | ---: | --- |
| 向量 top6（改前） | 10/10 | 单路向量召回，无相关性判断 |
| 向量 top4（同预算对照） | 10/10 | 只把条数压到 4，说明命中差异不是条数造成的 |
| 混合召回池（向量 10 + BM25 10 去重） | 10/10 | 中文提问对英文正文时 BM25 很难进池，池子基本等于向量 top10 |
| 相似度过滤后 | 10/10 | 这一批候选都在阈值之上，没有误杀 |
| gte-rerank-v2 精排 top4 | 10/10 | 重排直接用「同页拼接上下文」打分 |
| 精排 + 同页相邻拼接 | 10/10 | 最终喂给模型的片段，答案不再是半句话 |

### 切片粒度对比：100 字符 → 350 字符

同一套脚本、同一批问题、真实模型，只换索引粒度：

| 指标 | 100 字符切片（上一版） | 350 字符切片（本版） |
| --- | ---: | ---: |
| 索引片段数 | 875 | 234 |
| 向量 top6 证据命中 | 9/10 | 10/10 |
| 混合 + 精排后证据命中 | 10/10 | 10/10 |
| 页码命中 | 10/10 | 10/10 |
| 平均页码精度（按返回片段统计） | 74% | 58% |
| 每问平均返回条数 | 3.2 段 | 3.1 段 |
| 每问上下文字符数 | 717 | 2232 |
| 无关问题最高 cosine | 0.58–0.64 | 0.48–0.60 |

读法（不修饰数据）：切片变大后，单路向量 top6 就能取到全部 10 题的答案原文（上一版 9/10），索引条数降到原来的 27%；代价是每段正文变长，按「片段是否落在答案页」统计的精度从 74% 降到 58%，每问上下文从 717 字符涨到 2232 字符。证据命中与页码命中没有变化，也就是说「能不能答对」没变，「喂进去多少字」变多了。

顺带测了一个可调项：350 字符本身已是完整句子，同页相邻拼接会变成重复扩写——把 `RETRIEVAL_CONTEXT_NEIGHBORS` 设为 0，每问上下文降到 1171 字符（4.0 段），精排阶段证据仍是 10/10。这一项本轮没改默认值，留作按需开关。

已知限制（如实记录）：

- 手册是英文、提问多为中文时，余弦相似度与重排分数的区分度有限：无关问题（如「公司食堂几点开饭？」）最高 cosine 仍在 0.48–0.60，会被召回。当前阈值 0.35 偏保守，优先保证不漏召回；要真正做到「手册没有就拒答」，需要先做查询翻译/中文索引，或让模型在无片段时明确说明。3 条无关问题实测改后仍返回片段（拒答 0/3），改前是 6 条无关片段，至少不再喂 6 段噪声。
- 切片变大提升了召回密度，但压低了「片段级」精度指标，也让单次上下文变大；真正的取舍点在上面那张对比表里，可以按部署的 token 预算选择粒度，重建索引即可切换。
- 精排后近重复收敛会让返回条数在 2–4 之间浮动（平均 3.1 段），比原来固定 6 段更省上下文，但同一段落只保留一条，不会为凑数补位。
- BM25 对中文提问命中不了英文正文（分词语言不匹配），目前主要由向量一路承担跨语言召回。

复现（重建索引 → 跑评测）：

```powershell
cd backend
uv run --frozen python -X utf8 -E tests/rag/rebuild_index.py
uv run --frozen python -X utf8 -E tests/rag/eval_retrieval.py
```

重建脚本先切片、确认 embedding 可用，再删掉旧 collection 导入新片段，打印「新增 N 段，collection 现有 M 段」；评测脚本只读现有索引、只用 stdout 输出报告，不写文件，重排失败会打印 warning 并继续。本次实测输出留在 `docs/eval-350.txt`。

## 亮点二：工具调用校验 + 重试

三个只读工具（员工查询、部门查询、手册检索）在**执行前**先过一遍严格的 pydantic 校验，校验失败不抛异常，而是把结构化错误喂回模型让它自己改参数，改不对就有上限地停手。

| 步骤 | 做法 | 关键实现 |
| --- | --- | --- |
| 1. 参数 schema | 每个工具一套严格模型：`user_name` 1–50 字符、`employee_no` 限 `^[A-Za-z0-9_-]{1,50}$`、`employee_id` 正整数（拒 bool / 小数，接受纯数字字符串）、`email` 邮箱、`query` 1–500 字符，多余字段直接拒绝 | `backend/app/ai/tools/validation.py` |
| 2. 校验拦截 | `@tool` 的 `args_schema` 故意保持宽松，严格校验放在函数体内执行：这样 `ValidationError` 不会在进入函数体前把 `ToolNode` 打崩，而是变成一条结构化工具结果 | `oa_tools.py::_validate_call` |
| 3. 错误可读 | 每个字段错误都给「期望什么 / 你传了什么 / 请修正后重试」，例如：`参数 employee_id 格式错误：期望正整数（如 12），你传入的是 "abc"。请修正后重试。` | `validation.py::validate_args` |
| 4. 重试上限 | 同一 `thread_id` + 工具连续参数错误最多 2 次；第 3 次返回「已连续 2 次参数校验未通过，请让用户直接提供准确信息」，`retry=false`，模型停止猜测 | `retry.py::ToolRetryTracker`、`MAX_FORMAT_RETRIES` |
| 5. 错误分类 | `invalid_arguments`（可重试）／`not_found` 与业务无结果（不重试，如实回答）／`system_error`（不重试，脱敏文案，不泄露异常原文与路径） | `oa_tools.py::_employee_call` |
| 6. 日志与指标 | 每次调用记 `total / success / format_error / business_miss / system_error / retry / retry_exhausted` 与各字段错误计数；日志只记异常类名、入参截断 60 字符并转义换行。`app/main.py` 把 root logger 配到 INFO，服务运行时日志里能直接看到 `tool_call tool=get_user_department outcome=success retries=0` | `metrics.py` |
| 7. 员工字段校验 | 写接口补上 `birth_date`、`entry_date`（必须是真实日期，`YYYY/MM/DD` 归一成 `YYYY-MM-DD`）、`phone`（`^\+?[0-9][0-9\- ]{5,19}$`）、`email`（邮箱）校验；列类型仍是 `str`，不动 SQLite 现有数据 | `api/schema/personnel.py::EmployeeFieldRules` |

一次完整的失败-修正链路（真实图、脚本化模型，见 `docs/tool-validation-demo.png` 与 `docs/tool-validation-demo.md`）：

```
[模型 → 工具] get_user_info {'user_name': 'jack', 'employee_id': 'abc'}
[工具返回]    {"status": "invalid_arguments", "error": "参数 employee_id 格式错误：期望正整数（如 12），你传入的是 \"abc\"。请修正后重试。", ...}
[模型 → 工具] get_user_info {'user_name': 'jack', 'employee_id': 1}
[工具返回]    {"name": "jack", "employee_no": "1", ..., "status": "ok", "employee_status": 2}
```

连续三次错误时的最后一跳（不再是普通错误，而是停止猜测）：

```
[工具返回] {"status": "invalid_arguments", "error": "这个工具的调用已连续 2 次参数校验未通过。请让用户直接提供准确信息…", "retry": false}
```

演示与测试结果（同一批数据，本地可复现）：

| 场景 | 结果 |
| --- | --- |
| 工号传成字符串 `"abc"` → 模型改用 `employee_id=1` | 结构化错误 → 重试 1 次后查询成功 |
| 连续三次传错 `"abc"` | 第 3 次返回 `retry_exhausted`，提示转问用户，实库零查询 |
| 查无此人 | `status=not_found`，不消耗重试次数，直接如实回答 |
| 数据库故障（注入 `RuntimeError`） | `status=system_error`，返回「暂时不可用」，异常原文与内部路径不外泄 |
| 单元测试 | `backend/tests/test_tool_validation.py` 32 例 + 既有回归适配，全量 102 例通过 |

演示与复现：

```powershell
cd backend
# 端到端演示（真实 agent 图，脚本化模型，离线可跑）
uv run --frozen python -X utf8 -E tests/tool_validation_demo.py
# 单测
uv run --frozen python -E -m unittest discover -s tests -p "test_*.py"
```

取舍说明（如实记录）：

- 原三个工具的参数里没有日期和电话，要让「日期格式错 / 电话格式错」有真实载体，日期与电话的严格校验落在员工**写**接口的 schema 上（并保持列类型为 `str`）；只读工具侧则新增 `employee_id`（正整数）与 `email`（邮箱）两种定位方式，`EmployeeRepository.get_employee_by_email` 同步补上。所有提供的标识必须指向同一个人，否则按 `not_found` 处理，不猜。
- 成败状态用 `status` 表达（`ok / not_found / invalid_arguments / system_error`），员工自身的人事状态移到 `employee_status`，避免两个「status」互相覆盖；系统提示词已同步说明。
- 重试计数是进程内、按 `thread_id + 工具` 维度存的（`ToolRetryTracker`），重启即清零；没有引入 Redis，单机部署够用。
- 无关问题仍然会召回片段是亮点一遗留问题（中文提问 + 英文手册），本轮不重复处理。

## 亮点三：分层记忆（工作记忆 + 会话摘要 + 长期记忆）

以前每次调用都把整段历史塞进上下文：对话一长成本线性上涨，迟早顶到上下文上限。现在改成三层记忆，各管一段，配上一道写入门槛。

| 层 | 存什么 | 放哪 | 关键实现 |
| --- | --- | --- | --- |
| 工作记忆 | 当前会话最近 10 轮原文，逐字保留 | LangGraph checkpoint | `prepare_memory` 入口节点按 `MEMORY_WINDOW_TURNS` 算切点，超出部分从 graph 状态里删掉（`RemoveMessage`） |
| 会话摘要 | 早期对话压成「用户目标 / 已确认事实 / 未决问题」三段摘要 | SQLite `conversation_summary` 表 | 轮次超窗口或字符估算超 `MEMORY_CONTEXT_CHAR_BUDGET` 时触发，新摘要与旧摘要合并后覆盖写入，记 `covered_messages` 便于追溯 |
| 长期记忆 | 跨会话的稳定事实：姓名、偏好、长期目标 | SQLite `long_term_memory` 表 | 每轮回答后由 `remember` 节点抽取，冲突时旧记录标 `superseded` 并把 `superseded_by` 指向新记录，**不删除** |

注入方式：新会话开始时，`prepare_memory` 读摘要 + 全部 active 长期记忆，`build_memory_block` 拼成不超过 `MEMORY_BLOCK_CHAR_BUDGET`（1500 字符）的记忆块，摘要优先，内存不足时先挤掉较旧的记忆行；`call_model` 把它追加到系统提示词，并附一句「记忆块可能不完整或已经过期，以用户当前说的话为准」。

写入门槛与防污染，四道闸依次收紧：

1. **cue 前置过滤**：消息里没有「记住 / 记一下 / 别忘 / 记得」或「我叫 / 我偏好 / 我习惯 / 默认」这类线索，压根不调用模型抽取，省钱也省时（`extraction.should_consider`）。
2. **模型只提炼不改写**：抽取提示词限定只取姓名、偏好、长期目标、稳定身份信息，明确禁止寒暄和「今天 / 这次 / 明天」这类临时信息，并要求逐字给出 `quote`。
3. **quote 必须原文子串**：`content` 或 `quote` 在用户原话里找不到，就整条丢弃——模型推测的东西进不了库。
4. **「记住」兜底**：用户说「记住……」而抽取没给出可用事实时，把原话按 `note` 类型存下来，键为「用户要求记住」，绝不编造内容。

记忆可查可删（本轮做的是 API，不做前端入口）：

| 接口 | 作用 |
| --- | --- |
| `GET /memory?status=active|superseded|all` | 按状态列出长期记忆，带 `id / kind / key / content / quote / status / superseded_by / created_at` |
| `DELETE /memory/{id}` | 删除一条记忆，不存在返回 404 |
| `GET /memory/summary?thread_id=…&agent_id=…` | 查看某会话的摘要与覆盖消息数 |
| `DELETE /memory/summary` | 删除某会话摘要（删会话时同事务内一并清理） |

配置项（`backend/app/core/config.py`，都可用 `.env` 覆盖）：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `MEMORY_ENABLED` | `true` | 总开关，关掉后不裁剪、不写入、不注入 |
| `MEMORY_WINDOW_TURNS` | `10` | 保留的最近轮数 |
| `MEMORY_CONTEXT_CHAR_BUDGET` | `6000` | 上下文字符预算，超了提前压缩 |
| `MEMORY_BLOCK_CHAR_BUDGET` | `1500` | 注入系统提示词的记忆块上限 |
| `MEMORY_MAX_FACTS` | `3` | 单轮最多写入的长期记忆条数 |
| `MEMORY_SUMMARY_MODEL` | `None` | 摘要/抽取专用模型，留空跟随当前会话模型 |

端到端演示（真实 agent 图，只有对话模型、摘要模型、抽取模型被脚本化，离线零成本，见 `docs/layered-memory-demo.md`）：

```
第3轮后 原文保留=['第2轮问题…', '第3轮问题…'] 摘要覆盖消息数=2
第5轮后 原文保留=['第4轮问题…', '第5轮问题…'] 摘要覆盖消息数=6
[第5轮] 注入的记忆块：【本次会话早期对话摘要】 | 用户目标：确认年假天数 | …
场景二：30 轮后原文只剩最近 2 轮，摘要覆盖 56 条消息，仍含第 1 轮的内容
场景三：会话 A 说“记住我叫张三” → 会话 B 新开，系统提示词里出现 - 名字：张三
场景四：改口“我偏好英文” → 中文那条 status=superseded、superseded_by=3，英文那条 active
场景五：“我今天下午请假”无 cue 不抽取；“记住我的工号是 A001” 的推测被丢弃，只留原话 note
场景六：MEMORY_ENABLED=false → 原文 4 轮全留、摘要为 None、不注入记忆块
```

测试结果：

| 场景 | 结果 |
| --- | --- |
| 窗口裁剪 + 摘要注入 | 保留最近 2 轮，摘要覆盖早期消息并进入系统提示词 |
| 30 轮长对话追问早期内容 | 摘要覆盖 56 条消息，含第 1 轮原话，上下文只剩 2 轮 |
| 跨会话回忆名字 | 新 thread 直接答得出「张三」，来源会话记在 `source_thread_id` |
| 记忆冲突 | 新值 active、旧值 superseded 且指向新记录，注入时只出现新值 |
| 临时信息 | 不建表行 |
| 模型推测 | quote 不在原文即丢弃，只留用户原句 |
| `MEMORY_ENABLED=false` | 不裁剪、不写入、不注入 |
| 摘要失败（模型返回空） | 记 warning 后跳过压缩，对话照常完成，历史不丢 |
| 单元测试 | `backend/tests/test_memory_core.py` 15 例 + `test_regressions.py` 新增 `LayeredMemoryRegressions` 8 例，全量 125 例通过 |

复现：

```powershell
cd backend
uv run --frozen python -X utf8 -E tests/memory_demo.py
uv run --frozen python -X utf8 -E -m unittest discover -s tests -p "test_*.py"
```

取舍说明（如实记录）：

- 压缩切点只允许落在 HumanMessage 上，且被删前缀的最后一条不能是带 `tool_calls` 的 AIMessage、被删消息的 id 必须齐全；任一条不满足就放弃本轮压缩。宁可多花一点 token，也不制造「工具调用有问无答」的坏历史。
- 摘要与抽取都跑在回答之后或之前的一次额外模型调用上，`MEMORY_SUMMARY_MODEL` 可以单独指定便宜模型；`should_consider` 前置过滤让大多数闲聊轮次完全不产生这次调用。
- 长期记忆按 `key` 判冲突，`key` 由模型生成，同一件事换个说法（如「偏好:语言」与「语言偏好」）会被当成两条。目前靠注入时按时间倒序、提示词「以当前说法为准」兜底，没有做语义合并。
- 摘要表按 `thread_key`（`agent_id:thread_id`）一行，删会话时同事务删除；长期记忆是跨会话共享的，删会话不清记忆，需要用户在记忆接口里显式删除。
- 记忆块用 `[:char_budget]` 硬截断，理论上可能切在半行/半句上；当前 1500 字符预算下正常内容不会触发。

## 亮点四：引用接地（强制检索 + 无证据拒答 + 页码校验）

模型原先完全自行决定是否调用检索工具，实测会跳过工具、直接用自身知识编造制度和页码：问「直系亲属去世给几天丧假」，手册原文是 5 天、第 17 页，模型答「3 天、《员工手册》第 3.2.1 条 P24」，前端连引用卡片都没有。现在把接地做成图里的确定性步骤，而不是提示词里的一句期望：

1. **检索前置**：新增 `ground` 节点，在模型之前跑。识别为制度类问题（关键词启发式，覆盖假期、报销、考勤、社保等 45 个词）时直接调用 `aretrieve_handbook`，并把结果以一对合成的 `search_handbook` 工具消息写进状态——前端照常显示「查看处理过程」和引用卡片，模型必须面对真实片段作答。
2. **无证据拒答**：检索为空时提示词切到「只允许说手册中没有找到」，并要求给出换关键词或咨询 HR 的下一步，禁止用自身知识补制度细节。
3. **页码校验 + 兜底**：`verify` 节点解析答案里的 `[文件名，第N页]`，逐条比对证据集合；出现不存在的页码或文件名、以及有证据却没标注来源，最多重写 `GROUNDING_MAX_RETRY` 次（重写调用打 `skip_stream` 标签，不会把 token 混进已流式输出的答案），仍不合格就换成只用真实片段原文的兜底回答。校验结果复用同一条消息 id，前端直接覆盖原回答，不会多出一条气泡。
4. **「没找到」不带引用**：说明性回答不构成事实主张，声明没找到时去掉来源标签，避免「手册里没有这条规定 [第 17 页]」这种自相矛盾的呈现。

实测（350 字符索引 + `qwen-plus` + `gte-rerank-v2`）：

| 提问 | 回答 | 引用 | 结论 |
| --- | --- | --- | --- |
| 直系亲属去世，公司给几天带薪丧假？ | 5 天带薪丧假 | EmployeeHandbook.pdf 第 17 页（回答引用） | 与手册原文一致 |
| 全职员工第三年能休几天年假？ | 15 天（三周） | EmployeeHandbook.pdf 第 15 页（回答引用） | 与手册原文一致 |
| 产假有多少天？ | 手册中没有找到关于产假天数的具体规定 | 无引用 | 拒答，不编造 |
| 公司年会抽奖规则是什么？ | 手册中未找到相关内容，建议确认规则发布渠道 | 无引用 | 拒答，不编造 |

开关：`GROUNDING_ENABLED`（默认开）、`GROUNDING_MAX_RETRY`、`GROUNDING_MIN_EVIDENCE`。关掉后退回原来的「模型自行决定是否调用工具」行为。

## 测试

回归测试使用临时数据库与本地 fake 模型，不调用付费服务。当前全量 **181 例**（其中切片配置与索引重建 13 例：`tests/test_handbook_chunking.py`、`test_handbook_index_reset.py`、`test_handbook_rebuild.py`；引用接地 43 例：`tests/test_grounding.py`、`test_grounding_graph.py`）。

```powershell
cd backend
uv run --frozen python -E -m unittest discover -s tests -p "test_*.py" -v

cd ../frontend
pnpm test
pnpm exec tsc --noEmit
```

## 说明

本项目未内置账号鉴权，默认仅监听本机。对外部署前请自行配置认证与访问控制。
