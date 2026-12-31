"use client";

import React, { useEffect, useState } from "react";
import { ConfigProvider, theme } from "antd";
import zhCN from "antd/locale/zh_CN";
import "./globals.css";
import "./chat/chat-components.css";
import { ChatProvider, useLayoutContext } from "./layout-context";
import Sidebar from "./components/Sidebar";
import AgentSwitcher from "./components/AgentSwitcher";
import KnowledgePanel from "./components/KnowledgePanel";
import Modal from "./components/Modal";
import { BrandMark, Icon } from "./components/Icons";

function ChatShell({ children, dark, setDark }: { children: React.ReactNode; dark: boolean; setDark: (dark: boolean) => void }) {
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const [knowledgeOpen, setKnowledgeOpen] = useState(true);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const { agentId, selectAgent, ready } = useLayoutContext();
  useEffect(() => { if (!mobileOpen) return; const handler = (event: KeyboardEvent) => { if (event.key === "Escape") setMobileOpen(false); }; window.addEventListener("keydown", handler); return () => window.removeEventListener("keydown", handler); }, [mobileOpen]);
  return <div className={`zc-app ${collapsed ? "zc-sidebar-small" : ""} ${knowledgeOpen ? "zc-has-knowledge" : ""}`}>
    <Sidebar collapsed={collapsed} mobileOpen={mobileOpen} dark={dark} onToggle={() => setCollapsed(v => !v)} onClose={() => setMobileOpen(false)} onTheme={() => setDark(!dark)} onSettings={() => setSettingsOpen(true)}/>
    <main className="zc-main"><header className="zc-header"><button className="zc-icon-button zc-mobile-menu" aria-label="打开会话侧栏" onClick={() => setMobileOpen(true)}><Icon name="menu"/></button><AgentSwitcher value={agentId} onChange={selectAgent} disabled={!ready}/><div className="zc-header-actions"><span className="zc-model-badge"><span/>qwen-plus<small>大语言模型</small></span><span className="zc-header-divider"/><button className={`zc-icon-button zc-knowledge-toggle ${knowledgeOpen ? "is-active" : ""}`} aria-label={knowledgeOpen ? "关闭知识库面板" : "打开知识库面板"} aria-expanded={knowledgeOpen} onClick={() => setKnowledgeOpen(v => !v)} title="知识空间"><Icon name="knowledge" size={20}/></button></div></header><div className="zc-main-content">{children}</div></main>
    {knowledgeOpen && <KnowledgePanel onClose={() => setKnowledgeOpen(false)}/>}
    {settingsOpen && <Modal title="设置" onClose={() => setSettingsOpen(false)}><div className="zc-modal-body"><div className="zc-settings-brand"><BrandMark size={48}/><div><h3>智聊 ZhiChat</h3><p>让想法发生，让工作轻一点。</p></div></div><h3 className="zc-settings-label">外观</h3><div className="zc-theme-options"><button className={!dark ? "is-selected" : ""} onClick={() => setDark(false)}><Icon name="sun"/>浅色模式{!dark && <Icon name="check" size={16}/>}</button><button className={dark ? "is-selected" : ""} onClick={() => setDark(true)}><Icon name="moon"/>深色模式{dark && <Icon name="check" size={16}/>}</button></div><h3 className="zc-settings-label">当前模型</h3><div className="zc-setting-info"><span>语言模型</span><strong>qwen-plus</strong></div><p className="zc-settings-note">模型由后端配置管理。会话保存在当前浏览器中；存储不可用时，会自动使用本次访问的内存存储。</p></div></Modal>}
  </div>;
}

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const [dark, setDarkState] = useState(false);
  useEffect(() => { let saved: string | null = null; try { saved = window.localStorage.getItem("zhichat-theme"); } catch { /* appearance remains available in memory */ } const initial = saved === "dark" || (saved !== "light" && window.matchMedia("(prefers-color-scheme: dark)").matches); setDarkState(initial); document.documentElement.dataset.theme = initial ? "dark" : "light"; }, []);
  function setDark(value: boolean) { setDarkState(value); document.documentElement.dataset.theme = value ? "dark" : "light"; try { window.localStorage.setItem("zhichat-theme", value ? "dark" : "light"); } catch { /* preserve current appearance */ } }
  return <html lang="zh-CN" suppressHydrationWarning><head><title>智聊 ZhiChat · 你的 AI 工作空间</title><meta name="description" content="智聊 ZhiChat，连接灵感、知识与团队的 AI 工作空间。"/></head><body><ConfigProvider locale={zhCN} theme={{ algorithm: dark ? theme.darkAlgorithm : theme.defaultAlgorithm, token: { colorPrimary: "#4F46E5", borderRadius: 12, fontFamily: 'Inter, -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif' } }}><ChatProvider><ChatShell dark={dark} setDark={setDark}>{children}</ChatShell></ChatProvider></ConfigProvider></body></html>;
}
