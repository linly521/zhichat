"use client";
import { useState } from "react";
import { useLayoutContext } from "../layout-context";
import { BrandMark, Icon } from "./Icons";

function timeLabel(timestamp: number) {
  return new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric" }).format(timestamp);
}

export default function Sidebar({ collapsed, mobileOpen, dark, onToggle, onClose, onTheme, onSettings }: { collapsed: boolean; mobileOpen: boolean; dark: boolean; onToggle: () => void; onClose: () => void; onTheme: () => void; onSettings: () => void }) {
  const { sessions, currentThreadId, ready, newChat, selectSession, deleteSession } = useLayoutContext();
  const [deleting, setDeleting] = useState<string | null>(null);
  const sorted = [...sessions].sort((a, b) => b.lastUpdated - a.lastUpdated);
  function create() { newChat(); onClose(); }
  return <>
    {mobileOpen && <button className="zc-sidebar-backdrop" aria-label="关闭会话抽屉" onClick={onClose}/>}
    <aside className={`zc-sidebar ${collapsed ? "is-collapsed" : ""} ${mobileOpen ? "is-mobile-open" : ""}`} aria-label="会话侧栏">
      <div className="zc-brand-row"><button className="zc-brand" onClick={create} title="智聊 ZhiChat 首页"><BrandMark/><span>智聊 <small>ZhiChat</small></span></button><button className="zc-icon-button zc-sidebar-collapse" title={collapsed ? "展开侧栏" : "收起侧栏"} aria-label={collapsed ? "展开侧栏" : "收起侧栏"} onClick={onToggle}><Icon name="panel" size={18}/></button><button className="zc-icon-button zc-mobile-close" aria-label="关闭侧栏" onClick={onClose}><Icon name="close"/></button></div>
      <button className="zc-new-chat" onClick={create} disabled={!ready} title="新建对话"><Icon name="plus"/><span>新建对话</span><kbd>＋</kbd></button>
      <div className="zc-session-heading"><span>最近对话</span><span>{sessions.length.toString().padStart(2, "0")}</span></div>
      <nav className="zc-session-list" aria-label="历史对话">
        {!ready ? <div className="zc-sidebar-skeleton" aria-label="正在加载会话">{[1,2,3,4].map(i => <div key={i} className="zc-skeleton"/>)}</div> : sorted.length ? sorted.map(session => <div key={session.threadId} className={`zc-session ${currentThreadId === session.threadId ? "is-active" : ""}`}>
          <button className="zc-session-main" onClick={() => { selectSession(session.threadId); onClose(); }} aria-current={currentThreadId === session.threadId ? "page" : undefined} title={session.name}><Icon name="chat" size={18}/><span className="zc-session-copy"><span>{session.name || "新对话"}</span><time dateTime={new Date(session.lastUpdated).toISOString()}>{timeLabel(session.lastUpdated)}</time></span></button>
          <button className="zc-session-delete zc-icon-button" aria-label={`删除对话 ${session.name}`} disabled={deleting === session.threadId} onClick={async () => { setDeleting(session.threadId); try { await deleteSession(session.threadId); } finally { setDeleting(null); } }}><Icon name="trash" size={16}/></button>
        </div>) : <div className="zc-session-empty"><Icon name="chat" size={24}/><p>让想法从这里开始</p><span>新的对话会保存在这里</span></div>}
      </nav>
      <div className="zc-sidebar-bottom"><button className="zc-sidebar-action" onClick={onTheme} title={dark ? "切换浅色模式" : "切换深色模式"}><Icon name={dark ? "sun" : "moon"} size={19}/><span>{dark ? "浅色模式" : "深色模式"}</span><span className={`zc-toggle ${dark ? "is-on" : ""}`} aria-hidden="true"/></button><button className="zc-sidebar-action" onClick={onSettings} title="设置"><Icon name="settings" size={19}/><span>设置</span><Icon name="chevronDown" size={14}/></button><div className="zc-profile"><div className="zc-profile-avatar">Z</div><div><strong>我的工作空间</strong><span>智聊 · 每天多一点可能</span></div><span className="zc-profile-dot"/></div></div>
    </aside>
  </>;
}
