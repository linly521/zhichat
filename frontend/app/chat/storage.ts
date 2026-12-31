import { ChatSession, Message, ThreadMessages, ToolCall } from "./types/chat.types";

export const DEFAULT_AGENT = "oa-assistant";
export const AGENTS = new Set([
  "general-assistant", "math-assistant", "code-assistant", DEFAULT_AGENT, "multi-agent-supervisor",
]);

type ReadStorage = Pick<Storage, "getItem"> & Partial<Pick<Storage, "key" | "length">>;
type WriteStorage = ReadStorage & Pick<Storage, "setItem" | "removeItem">;
const SESSION = "chatSession-v2-";
const MESSAGE = "chatMessage-v2-";
const DELETED = "chatDeleted-v2-";
const sessionKey = (id: string) => SESSION + encodeURIComponent(id);
const messagePrefix = (id: string) => MESSAGE + encodeURIComponent(id) + ":";

function keys(storage: ReadStorage): string[] {
  return storage.key ? Array.from({ length: storage.length || 0 }, (_, index) => storage.key!(index))
    .filter((key): key is string => key !== null) : [];
}

function parse(value: string | null): unknown {
  try { return JSON.parse(value || "null"); } catch { return null; }
}

function object(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

function session(value: unknown): ChatSession | null {
  if (!object(value) || typeof value.threadId !== "string" || !value.threadId) return null;
  return {
    threadId: value.threadId,
    name: typeof value.name === "string" ? value.name : "新对话",
    lastUpdated: typeof value.lastUpdated === "number" && Number.isFinite(new Date(value.lastUpdated).getTime())
      ? value.lastUpdated : 0,
    agentId: typeof value.agentId === "string" && AGENTS.has(value.agentId) ? value.agentId : DEFAULT_AGENT,
  };
}

function message(value: unknown, restoreInterrupted: boolean): Message | null {
  if (!object(value) || typeof value.id !== "string" || !value.id || typeof value.content !== "string" ||
    !["user", "ai", "tool"].includes(String(value.type))) return null;
  const result: Message = { id: value.id, type: value.type as Message["type"], content: value.content };
  if (["streaming", "complete", "stopped", "error"].includes(String(value.status))) {
    result.status = restoreInterrupted && value.status === "streaming" ? "stopped" : value.status as Message["status"];
  }
  if (object(value.toolCall) && Array.isArray(value.toolCall.calls)) {
    const calls = value.toolCall.calls.flatMap((call): ToolCall[] => {
      if (!object(call) || typeof call.name !== "string" || !object(call.args) ||
        !(call.id === null || typeof call.id === "string")) return [];
      return [{ id: call.id as string | null, name: call.name, args: call.args,
        ...(typeof call.result === "string" ? { result: call.result } : {}) }];
    });
    if (calls.length) result.toolCall = { calls };
  }
  return result;
}

export function isThreadDeleted(storage: ReadStorage, threadId: string): boolean {
  return storage.getItem(DELETED + encodeURIComponent(threadId)) !== null;
}

export function isChatStorageKey(key: string | null): boolean {
  return key === null || key === "chatSessions" ||
    ["chatMessages-", SESSION, MESSAGE, DELETED].some((prefix) => key.startsWith(prefix));
}

export function loadSessions(storage: ReadStorage): ChatSession[] {
  const result = new Map<string, ChatSession>();
  const legacy = parse(storage.getItem("chatSessions"));
  for (const item of Array.isArray(legacy) ? legacy : []) {
    const entry = session(item);
    if (entry && !result.has(entry.threadId)) result.set(entry.threadId, entry);
  }
  for (const key of keys(storage).filter((key) => key.startsWith(SESSION))) {
    const entry = session(parse(storage.getItem(key)));
    if (entry && key === sessionKey(entry.threadId)) result.set(entry.threadId, entry);
  }
  return Array.from(result.values()).filter((entry) => !isThreadDeleted(storage, entry.threadId));
}

function messageRecords(storage: ReadStorage, threadId: string, restoreInterrupted: boolean) {
  const result = new Map<string, { message: Message; order: number }>();
  const legacy = parse(storage.getItem("chatMessages-" + threadId));
  (Array.isArray(legacy) ? legacy : []).forEach((item, order) => {
    const entry = message(item, restoreInterrupted);
    if (entry && !result.has(entry.id)) result.set(entry.id, { message: entry, order });
  });
  const prefix = messagePrefix(threadId);
  for (const key of keys(storage).filter((key) => key.startsWith(prefix))) {
    const value = parse(storage.getItem(key));
    if (!object(value) || typeof value.order !== "number" || !Number.isFinite(value.order)) continue;
    const entry = message(value.message, restoreInterrupted);
    if (entry && key === prefix + encodeURIComponent(entry.id)) result.set(entry.id, { message: entry, order: value.order });
  }
  return result;
}

export function loadMessages(storage: ReadStorage, threadId: string, restoreInterrupted = true): Message[] {
  if (isThreadDeleted(storage, threadId)) return [];
  return Array.from(messageRecords(storage, threadId, restoreInterrupted).values())
    .sort((a, b) => a.order - b.order || a.message.id.localeCompare(b.message.id))
    .map((entry) => entry.message);
}

// Independent records are authoritative. Compatibility arrays cannot erase
// another tab's records when two tabs save their own conversations at once.
export function saveSession(storage: WriteStorage, value: ChatSession): ChatSession[] {
  if (!isThreadDeleted(storage, value.threadId)) storage.setItem(sessionKey(value.threadId), JSON.stringify(value));
  const sessions = loadSessions(storage);
  storage.setItem("chatSessions", JSON.stringify(sessions));
  return sessions;
}

export function saveMessages(storage: WriteStorage, threadId: string, changed: Message[]): Message[] {
  if (isThreadDeleted(storage, threadId)) return [];
  const records = messageRecords(storage, threadId, false);
  let order = Math.max(-1, ...Array.from(records.values(), (entry) => entry.order));
  for (const value of changed) {
    const record = { message: value, order: records.get(value.id)?.order ?? ++order };
    storage.setItem(messagePrefix(threadId) + encodeURIComponent(value.id), JSON.stringify(record));
    records.set(value.id, record);
  }
  const messages = loadMessages(storage, threadId, false);
  storage.setItem("chatMessages-" + threadId, JSON.stringify(messages));
  return messages;
}

export function deleteStoredSession(storage: WriteStorage, threadId: string): ChatSession[] {
  // Keep the marker: an idle tab can still hold this conversation in memory.
  storage.setItem(DELETED + encodeURIComponent(threadId), "1");
  storage.removeItem(sessionKey(threadId));
  const prefix = messagePrefix(threadId);
  for (const key of keys(storage).filter((key) => key.startsWith(prefix))) storage.removeItem(key);
  storage.removeItem("chatMessages-" + threadId);
  const remaining = loadSessions(storage);
  storage.setItem("chatSessions", JSON.stringify(remaining));
  return remaining;
}

export function loadHistory(storage: ReadStorage, sessions: ChatSession[], active: string | null): ThreadMessages {
  return Object.fromEntries(
    Array.from(new Set([...sessions.map((entry) => entry.threadId), ...(active ? [active] : [])]))
      .map((id) => [id, loadMessages(storage, id)]),
  );
}

export function threadFromPath(pathname: string): string | null {
  const match = /^\/chat\/([^/]+)\/?$/.exec(pathname);
  if (!match) return null;
  try { return decodeURIComponent(match[1]); } catch { return null; }
}

export function apiUrl(path: string): string {
  return (process.env.NEXT_PUBLIC_API_BASE_URL || "http://localhost:8000").replace(/\/$/, "") + path;
}
