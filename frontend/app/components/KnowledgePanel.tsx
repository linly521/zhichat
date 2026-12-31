"use client";
import { FormEvent, useEffect, useRef, useState } from "react";
import { apiUrl } from "../chat/storage";
import { Icon } from "./Icons";
import Modal from "./Modal";

type DocumentItem = { filename: string; chunk_count: number; status: "indexed" | "not_imported" };
type SearchResult = { filename: string; page: number | null; text: string };
type OrganizationItem = { id: number; name: string; position?: string; department_id?: number; parent_id?: number };

async function apiError(response: Response, fallback: string) {
  try { const data = await response.json(); if (typeof data.detail === "string") return `${fallback}（${data.detail}）`; } catch { /* no JSON detail */ }
  return `${fallback}（HTTP ${response.status}）`;
}

function OrganizationModal({ mode, onClose }: { mode: "employee" | "department"; onClose: () => void }) {
  const [items, setItems] = useState<OrganizationItem[]>([]);
  const [busy, setBusy] = useState(true);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  const [filter, setFilter] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    setBusy(true); setError("");
    void (async () => { try { const response = await fetch(apiUrl(mode === "employee" ? "/employee/get_all" : "/department/"), { signal: controller.signal }); if (!response.ok) throw new Error(await apiError(response, "加载组织数据失败")); const data = await response.json(); if (!Array.isArray(data)) throw new Error("组织数据格式无效"); if (!controller.signal.aborted) setItems(data); } catch (e) { if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "连接失败，请确认后端已启动"); } finally { if (!controller.signal.aborted) setBusy(false); } })();
    return () => controller.abort();
  }, [mode, retry]);
  const visible = items.filter(item => item.name?.toLowerCase().includes(filter.toLowerCase()));
  return <Modal title={mode === "employee" ? "员工数据" : "部门数据"} onClose={onClose}><div className="zc-modal-body"><p className="zc-muted">{mode === "employee" ? "查看团队成员和岗位信息。" : "查看组织中的部门信息。"}</p><div className="zc-filter"><Icon name="search" size={18}/><input aria-label="搜索名称" placeholder="按名称搜索…" value={filter} onChange={e => setFilter(e.target.value)}/></div>{busy ? <div className="zc-data-skeleton" aria-label="加载组织数据">{[1,2,3].map(i => <div key={i} className="zc-skeleton"/>)}</div> : error ? <div className="zc-inline-error" role="alert">{error}<button onClick={() => setRetry(v => v + 1)}>重试</button></div> : <div className="zc-organization-list">{visible.length ? visible.map(item => <article key={item.id}><span className="zc-org-icon"><Icon name={mode === "employee" ? "user" : "building"}/></span><div><strong>{item.name}</strong><span>{mode === "employee" ? item.position || "未设置岗位" : `部门编号 ${item.id}`}</span></div><span className="zc-small-tag">{mode === "employee" ? `部门 ${item.department_id || "未分配"}` : item.parent_id ? `上级 ${item.parent_id}` : "一级部门"}</span></article>) : <p className="zc-data-empty">{filter ? "没有匹配的结果" : "暂无数据"}</p>}</div>}</div></Modal>;
}

export default function KnowledgePanel({ onClose }: { onClose: () => void }) {
  const [documents, setDocuments] = useState<DocumentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reload, setReload] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [uploadStatus, setUploadStatus] = useState("");
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [searched, setSearched] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [organization, setOrganization] = useState<"employee" | "department" | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const tasks = useRef(new Set<AbortController>());
  useEffect(() => () => { tasks.current.forEach(task => task.abort()); }, []);
  useEffect(() => {
    const controller = new AbortController(); setLoading(true); setError("");
    void (async () => { try { const response = await fetch(apiUrl("/knowledge/documents"), { signal: controller.signal }); if (!response.ok) throw new Error(await apiError(response, "读取文档失败")); const data = await response.json(); if (!Array.isArray(data.documents)) throw new Error("文档列表格式无效"); if (!controller.signal.aborted) setDocuments(data.documents); } catch (e) { if (!controller.signal.aborted) setError(e instanceof Error && e.message !== "Failed to fetch" ? e.message : "暂时无法连接知识库，请确认后端已启动。"); } finally { if (!controller.signal.aborted) setLoading(false); } })();
    return () => controller.abort();
  }, [reload]);
  async function upload(file?: File) {
    if (!file || uploading) return;
    setUploadStatus("");
    if (!/\.(pdf|txt|md)$/i.test(file.name)) { setUploadStatus("请选择 PDF、TXT 或 Markdown 文件。"); return; }
    if (file.size > 10 * 1024 * 1024) { setUploadStatus("文件大小不能超过 10 MB。"); return; }
    const controller = new AbortController(); tasks.current.add(controller); setUploading(true);
    try { const form = new FormData(); form.append("file", file); const response = await fetch(apiUrl("/knowledge/upload"), { method: "POST", body: form, signal: controller.signal }); if (!response.ok) throw new Error(await apiError(response, "文档导入失败")); const data = await response.json(); setUploadStatus(`已导入 ${data.filename}，新增 ${data.added} 个知识片段。`); setReload(v => v + 1); } catch (e) { if (!controller.signal.aborted) setUploadStatus(e instanceof Error && e.message !== "Failed to fetch" ? e.message : "上传失败，请确认后端和向量模型配置。"); } finally { tasks.current.delete(controller); if (!controller.signal.aborted) setUploading(false); if (fileRef.current) fileRef.current.value = ""; }
  }
  async function search(event: FormEvent) {
    event.preventDefault(); if (!query.trim() || searching) return;
    const controller = new AbortController(); tasks.current.add(controller); setSearching(true); setSearchError(""); setSearched(false); setResults([]);
    try { const response = await fetch(apiUrl("/knowledge/search"), { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ query: query.trim(), limit: 3 }), signal: controller.signal }); if (!response.ok) throw new Error(await apiError(response, "检索失败")); const data = await response.json(); if (!Array.isArray(data.results)) throw new Error("检索结果格式无效"); setResults(data.results); setSearched(true); } catch (e) { if (!controller.signal.aborted) setSearchError(e instanceof Error && e.message !== "Failed to fetch" ? e.message : "检索失败，请检查后端连接。"); } finally { tasks.current.delete(controller); if (!controller.signal.aborted) setSearching(false); }
  }
  return <aside className="zc-knowledge-panel" aria-label="知识库面板"><div className="zc-knowledge-header"><div><Icon name="book" size={19}/><h2>知识空间</h2></div><button className="zc-icon-button" onClick={onClose} aria-label="关闭知识库面板"><Icon name="close" size={18}/></button></div><div className="zc-knowledge-scroll"><div className="zc-knowledge-intro"><span className="zc-eyebrow">YOUR KNOWLEDGE, CONNECTED</span><h3>让每一次回答<br/>都有据可依<span>。</span></h3><p>导入文档，让知识助手更懂你的工作。</p><div className="zc-knowledge-art" aria-hidden="true"><span/><span/><span/><Icon name="sparkles" size={23}/></div></div>
    <section className="zc-knowledge-section"><div className="zc-section-heading"><h3>知识文档</h3><span>{documents.length}</span></div><label className={`zc-upload-area ${uploading ? "is-busy" : ""}`}><input ref={fileRef} type="file" accept=".pdf,.txt,.md" disabled={uploading} onChange={event => void upload(event.target.files?.[0])}/><span className="zc-upload-icon"><Icon name="upload" size={21}/></span><strong>{uploading ? "正在解析并导入…" : "点击上传文档"}</strong><span>PDF、TXT、Markdown · 最大 10 MB</span></label>{uploading && <div className="zc-skeleton zc-upload-progress"/>}{uploadStatus && <p className="zc-upload-status" role="status">{uploadStatus}</p>}
    {loading ? <div className="zc-document-skeleton" aria-label="正在加载文档"><div className="zc-skeleton"/><div className="zc-skeleton"/></div> : error ? <div className="zc-inline-error" role="alert">{error}<button onClick={() => setReload(v => v + 1)}>重新连接</button></div> : <div className="zc-document-list">{documents.length ? documents.map(doc => <article key={doc.filename}><span className="zc-doc-icon"><Icon name="file" size={19}/></span><div><strong title={doc.filename}>{doc.filename}</strong><span>{doc.status === "indexed" ? `${doc.chunk_count} 个片段 · 已就绪` : "等待导入"}</span></div><span className={`zc-document-dot ${doc.status === "indexed" ? "is-ready" : ""}`} aria-label={doc.status === "indexed" ? "已索引" : "未导入"}/></article>) : <p className="zc-documents-empty">还没有文档，上传第一份知识吧。</p>}</div>}</section>
    <section className="zc-knowledge-section"><div className="zc-section-heading"><h3>检索测试</h3><span className="zc-small-label">预览匹配片段</span></div><form onSubmit={search} className="zc-retrieval-form"><input aria-label="知识库检索问题" placeholder="输入问题，查找相关内容…" value={query} maxLength={2000} onChange={event => setQuery(event.target.value)}/><button title="检索知识库" aria-label="检索知识库" disabled={searching || !query.trim()}><Icon name="search" size={18}/></button></form>{searching ? <div className="zc-data-skeleton" aria-label="正在检索"><div className="zc-skeleton"/><div className="zc-skeleton"/></div> : searchError ? <p className="zc-inline-error" role="alert">{searchError}</p> : results.length ? <div className="zc-search-results">{results.map((result, i) => <details key={`${result.filename}-${i}`}><summary><Icon name="file" size={14}/><span>{result.filename}{result.page ? ` · 第 ${result.page} 页` : ""}</span><Icon name="chevronDown" size={13}/></summary><p>{result.text}</p></details>)}</div> : <p className="zc-retrieval-hint">{searched ? "未找到相关片段，请尝试其他关键词。" : "试试搜索「年假申请流程」"}</p>}</section>
    <section className="zc-knowledge-section"><div className="zc-section-heading"><h3>组织数据</h3><span className="zc-small-label">OA</span></div><button className="zc-org-entry" onClick={() => setOrganization("employee")}><span><Icon name="users" size={19}/></span><div><strong>员工数据</strong><small>了解你的团队成员</small></div><Icon name="arrowUpRight" size={17}/></button><button className="zc-org-entry" onClick={() => setOrganization("department")}><span><Icon name="building" size={19}/></span><div><strong>部门数据</strong><small>查看组织与部门信息</small></div><Icon name="arrowUpRight" size={17}/></button></section>
    </div><div className="zc-knowledge-footer"><Icon name="sparkles" size={15}/><span>连接知识，让思考更进一步</span></div>{organization && <OrganizationModal mode={organization} onClose={() => setOrganization(null)}/>}</aside>;
}
