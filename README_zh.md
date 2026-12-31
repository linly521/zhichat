# 智聊 (ZhiChat)

[English](README.md) · 中文

面向企业内部的智能问答助手，基于 LangGraph、FastAPI、Next.js 与 Chroma：支持员工/部门信息查询、带页码引用的员工手册检索，并由监督者智能体统一调度数学、编程与通用对话专家。

## 功能

- **多智能体协作** —— 监督者按问题类型分派给数学、编程、通用专家
- **OA 数据查询** —— 员工与部门信息的新增、查询、更新、删除
- **带引用的手册检索** —— 答案标注来源 PDF 页码，检索为空时明确说明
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

## 测试

回归测试使用临时数据库与本地 fake 模型，不调用付费服务。

```powershell
cd backend
uv run --frozen python -E -m unittest discover -s tests -p "test_*.py" -v

cd ../frontend
pnpm test
pnpm exec tsc --noEmit
```

## 说明

本项目未内置账号鉴权，默认仅监听本机。对外部署前请自行配置认证与访问控制。
