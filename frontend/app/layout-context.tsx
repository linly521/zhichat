"use client";

import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { message as toast } from "antd";
import { v4 as uuidv4 } from "uuid";
import { ChatSession, Message, ThreadMessages } from "./chat/types/chat.types";
import {
  AGENTS, DEFAULT_AGENT, apiUrl, deleteStoredSession, isChatStorageKey, isThreadDeleted,
  loadHistory, loadMessages, loadSessions, saveMessages, saveSession, threadFromPath,
} from "./chat/storage";
import { useStreamChat } from "./chat/hooks/useStreamChat";
import { createResilientStorage } from "./chat/safe-storage";

interface LayoutContextType {
  agentId: string;
  currentThreadId: string | null;
  sessions: ChatSession[];
  messages: Message[];
  ready: boolean;
  isStreaming: boolean;
  sendMessage: (input: string) => Promise<void>;
  regenerateMessage: (messageId: string) => Promise<void>;
  cancelStream: () => void;
  newChat: () => void;
  selectAgent: (id: string) => void;
  selectSession: (id: string) => void;
  deleteSession: (id: string) => Promise<void>;
}

export const LayoutContext = createContext<LayoutContextType | null>(null);

function preserveStopped(messages: Message[], previous: Message[]): Message[] {
  // Restored streams have no live request in this tab. Reading their persisted
  // streaming value again must not turn their stopped UI back into a spinner.
  const stopped = new Set(previous.filter((item) => item.status === "stopped").map((item) => item.id));
  return messages.map((item) => item.status === "streaming" && stopped.has(item.id)
    ? { ...item, status: "stopped" } : item);
}

export function ChatProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const routerRef = useRef(router);
  routerRef.current = router;
  const pathname = usePathname();
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [history, setHistory] = useState<ThreadMessages>({});
  const [agentId, setAgentId] = useState(DEFAULT_AGENT);
  const [currentThreadId, setCurrentThreadId] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const selected = useRef<string | null>(null);
  const sessionsRef = useRef<ChatSession[]>([]);
  const historyRef = useRef<ThreadMessages>({});
  const storageRef = useRef<Storage | null>(null);
  const deleting = useRef(new Set<string>());
  const dirty = useRef(new Map<string, Map<string, Message>>());
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const warned = useRef(false);
  const mounted = useRef(false);

  const storageWarning = useCallback(() => {
    if (!warned.current) void toast.warning("浏览器存储不可用，当前会话将暂存在内存中，刷新后可能丢失。");
    warned.current = true;
  }, []);

  const flush = useCallback((publish = true) => {
    if (saveTimer.current !== null) clearTimeout(saveTimer.current);
    saveTimer.current = null;
    const storage = storageRef.current;
    if (!storage) return;
    let changed = false;
    for (const [threadId, messages] of Array.from(dirty.current)) {
      try {
        if (isThreadDeleted(storage, threadId)) {
          dirty.current.delete(threadId);
          continue;
        }
        const saved = preserveStopped(saveMessages(storage, threadId, Array.from(messages.values())),
          historyRef.current[threadId] || []);
        historyRef.current = { ...historyRef.current, [threadId]: saved };
        dirty.current.delete(threadId);
        changed = true;
      } catch { storageWarning(); }
    }
    if (changed && publish && mounted.current) setHistory(historyRef.current);
  }, [storageWarning]);

  const updateMessages = useCallback((threadId: string, update: (messages: Message[]) => Message[]) => {
    const storage = storageRef.current;
    if (!mounted.current || !storage || isThreadDeleted(storage, threadId)) return;
    const previous = historyRef.current[threadId] || [];
    const messages = update(previous);
    const before = new Map(previous.map((item) => [item.id, item]));
    const pending = dirty.current.get(threadId) || new Map<string, Message>();
    let finished = false;
    for (const item of messages) {
      if (before.get(item.id) === item) continue;
      pending.set(item.id, item);
      if (item.status && item.status !== "streaming") finished = true;
    }
    historyRef.current = { ...historyRef.current, [threadId]: messages };
    setHistory(historyRef.current);
    if (!pending.size) return;
    dirty.current.set(threadId, pending);
    if (finished) flush();
    else if (saveTimer.current === null) saveTimer.current = setTimeout(() => flush(), 250);
  }, [flush]);
  const { handleStream, cancel, streamingThreadId } = useStreamChat(updateMessages);

  useEffect(() => {
    mounted.current = true;
    const browser = window;
    let realStorage: Storage | null = null;
    const storage = createResilientStorage(() => {
      realStorage = browser.localStorage;
      return realStorage;
    }, storageWarning);
    storageRef.current = storage;
    let active = threadFromPath(browser.location.pathname);
    if (active && isThreadDeleted(storage, active)) {
      active = null;
      routerRef.current.replace("/chat");
    }
    sessionsRef.current = loadSessions(storage);
    historyRef.current = loadHistory(storage, sessionsRef.current, active);
    setSessions(sessionsRef.current);
    setHistory(historyRef.current);
    selected.current = active;
    setCurrentThreadId(active);
    setAgentId(sessionsRef.current.find((item) => item.threadId === active)?.agentId || DEFAULT_AGENT);
    setReady(true);

    const sync = (event: StorageEvent) => {
      if ((event.storageArea && event.storageArea !== realStorage) || !isChatStorageKey(event.key)) return;
      sessionsRef.current = loadSessions(storage);
      setSessions(sessionsRef.current);
      const next: ThreadMessages = {};
      const ids = new Set([...Object.keys(historyRef.current), ...sessionsRef.current.map((item) => item.threadId)]);
      for (const id of Array.from(ids)) {
        if (isThreadDeleted(storage, id)) {
          dirty.current.delete(id);
          continue;
        }
        const pending = dirty.current.get(id);
        const merged = new Map(preserveStopped(loadMessages(storage, id, false), historyRef.current[id] || [])
          .map((item) => [item.id, item]));
        for (const item of pending ? Array.from(pending.values()) : []) merged.set(item.id, item);
        next[id] = Array.from(merged.values());
      }
      historyRef.current = next;
      setHistory(next);
      if (selected.current && isThreadDeleted(storage, selected.current)) {
        cancel();
        const nextSession = sessionsRef.current[sessionsRef.current.length - 1];
        selected.current = nextSession?.threadId || null;
        setCurrentThreadId(selected.current);
        setAgentId(nextSession?.agentId || DEFAULT_AGENT);
        routerRef.current.replace(selected.current ? "/chat/" + encodeURIComponent(selected.current) : "/chat");
      }
    };
    const onPageHide = () => flush(false);
    browser.addEventListener("storage", sync);
    browser.addEventListener("pagehide", onPageHide);
    return () => {
      mounted.current = false;
      flush(false);
      browser.removeEventListener("storage", sync);
      browser.removeEventListener("pagehide", onPageHide);
    };
  }, [cancel, flush, storageWarning]);

  // Back, Forward, direct URLs, and sidebar actions share the same selection.
  useEffect(() => {
    if (!ready) return;
    let target = threadFromPath(pathname);
    const storage = storageRef.current!;
    if (target && isThreadDeleted(storage, target)) {
      target = null;
      routerRef.current.replace("/chat");
    }
    if (target === selected.current) return;
    cancel();
    selected.current = target;
    setCurrentThreadId(target);
    if (target) {
      const session = sessionsRef.current.find((item) => item.threadId === target);
      setAgentId(session?.agentId || DEFAULT_AGENT);
      if (!(target in historyRef.current)) {
        historyRef.current = { ...historyRef.current, [target]: loadMessages(storage, target) };
        setHistory(historyRef.current);
      }
    }
  }, [pathname, ready, cancel]);

  function navigate(threadId: string | null, replace = false) {
    if (threadId !== selected.current) cancel();
    selected.current = threadId;
    setCurrentThreadId(threadId);
    const path = threadId ? "/chat/" + encodeURIComponent(threadId) : "/chat";
    if (replace) routerRef.current.replace(path);
    else routerRef.current.push(path);
  }

  function selectSession(threadId: string) {
    const session = sessionsRef.current.find((item) => item.threadId === threadId);
    if (!session || deleting.current.has(threadId) || isThreadDeleted(storageRef.current!, threadId)) return;
    setAgentId(session.agentId);
    navigate(threadId);
  }

  function newChat() { cancel(); navigate(null); }
  function selectAgent(id: string) {
    if (!AGENTS.has(id)) return;
    setAgentId(id);
    newChat();
  }

  async function sendMessage(input: string) {
    if (!ready || !input.trim() || streamingThreadId || deleting.current.has(selected.current || "")) return;
    const storage = storageRef.current!;
    const threadId = selected.current && !isThreadDeleted(storage, selected.current) ? selected.current : uuidv4();
    const existing = loadSessions(storage).find((item) => item.threadId === threadId) ||
      sessionsRef.current.find((item) => item.threadId === threadId);
    const requestAgent = existing?.agentId || agentId;
    const session: ChatSession = existing
      ? { ...existing, lastUpdated: Date.now() }
      : { threadId, name: input.trim().slice(0, 24), agentId: requestAgent, lastUpdated: Date.now() };
    try { sessionsRef.current = saveSession(storage, session); }
    catch {
      sessionsRef.current = [...sessionsRef.current.filter((item) => item.threadId !== threadId), session];
      storageWarning();
    }
    setSessions(sessionsRef.current);
    navigate(threadId);
    await handleStream(input, threadId, requestAgent);
    flush();
  }

  async function deleteSession(threadId: string) {
    const session = sessionsRef.current.find((item) => item.threadId === threadId);
    if (!session || deleting.current.has(threadId)) return;
    deleting.current.add(threadId);
    if (selected.current === threadId) cancel();
    try {
      const response = await fetch(apiUrl("/chat/threads/" + encodeURIComponent(threadId) +
        "?agent_id=" + encodeURIComponent(session.agentId)), { method: "DELETE" });
      if (!response.ok) throw new Error("删除会话失败，请重试。");
      dirty.current.delete(threadId);
      try { sessionsRef.current = deleteStoredSession(storageRef.current!, threadId); }
      catch {
        sessionsRef.current = sessionsRef.current.filter((item) => item.threadId !== threadId);
        void toast.warning("会话已删除，但浏览器本地的历史记录未能同步更新。");
      }
      setSessions(sessionsRef.current);
      const nextHistory = { ...historyRef.current };
      delete nextHistory[threadId];
      historyRef.current = nextHistory;
      setHistory(nextHistory);
      if (selected.current === threadId) {
        const next = sessionsRef.current[sessionsRef.current.length - 1];
        if (next) setAgentId(next.agentId);
        navigate(next?.threadId || null, true);
      }
    } catch (error) {
      void toast.error(error instanceof Error ? error.message : "删除会话失败。");
    } finally { deleting.current.delete(threadId); }
  }

  async function regenerateMessage(messageId: string) {
    const threadId = selected.current;
    if (!ready || !threadId || streamingThreadId || deleting.current.has(threadId)) return;
    const storage = storageRef.current!;
    if (isThreadDeleted(storage, threadId)) return;
    const messages = historyRef.current[threadId] || [];
    const last = messages[messages.length - 1];
    if (!last || last.id !== messageId || last.type !== "ai") return;
    const previousUser = messages.slice(0, -1).reverse().find((item) => item.type === "user");
    if (!previousUser?.content.trim()) return;
    const session = sessionsRef.current.find((item) => item.threadId === threadId);
    await handleStream(previousUser.content, threadId, session?.agentId || agentId, messageId);
    flush();
  }

  return (
    <LayoutContext.Provider value={{
      agentId, currentThreadId, sessions, ready,
      messages: currentThreadId ? history[currentThreadId] || [] : [],
      isStreaming: !!streamingThreadId && streamingThreadId === currentThreadId,
      sendMessage, regenerateMessage, cancelStream: cancel, newChat, selectAgent, selectSession, deleteSession,
    }}>
      {children}
    </LayoutContext.Provider>
  );
}

export function useLayoutContext() {
  const context = useContext(LayoutContext);
  if (!context) throw new Error("useLayoutContext must be used within ChatProvider");
  return context;
}
