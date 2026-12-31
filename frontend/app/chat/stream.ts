import { Message, ToolCall } from "./types/chat.types";

export interface ChatEvent {
  type: "metadata" | "token" | "message" | "error" | "end";
  content?: unknown;
}

/** Parse complete SSE events across arbitrary UTF-8 network boundaries. */
export async function readChatStream(
  response: Response,
  onEvent: (event: ChatEvent) => void,
  signal: AbortSignal,
): Promise<void> {
  if (!response.ok) {
    throw new Error(`请求失败（${response.status}），请重试。`);
  }
  if (!response.body) throw new Error("服务器返回了空响应。");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let ended = false;
  const cancel = () => { void reader.cancel().catch(() => undefined); };
  signal.addEventListener("abort", cancel, { once: true });
  try {
    while (!ended) {
      if (signal.aborted) return;
      const { done, value } = await reader.read();
      if (signal.aborted) return;
      buffer += decoder.decode(value, { stream: !done });
      let boundary: RegExpExecArray | null;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const frame = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const data = frame.split(/\r?\n/)
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).replace(/^ /, ""))
          .join("\n");
        if (!data) continue; // Heartbeats and comments carry no data.
        const event = JSON.parse(data) as ChatEvent;
        if (!event || typeof event.type !== "string") throw new Error("服务端返回的事件格式无法识别。");
        if (event.type === "error") {
          throw new Error(typeof event.content === "string" ? event.content : "助手未能完成回复，请重试。");
        }
        if (event.type === "end") {
          ended = true;
          break;
        }
        onEvent(event);
      }
      if (done && !ended) throw new Error("响应提前结束，请重试。");
    }
  } finally {
    signal.removeEventListener("abort", cancel);
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export function applyChatEvent(message: Message, event: ChatEvent): Message {
  if (event.type === "token" && typeof event.content === "string") {
    return { ...message, content: message.content + event.content };
  }
  if (event.type !== "message" || !event.content || typeof event.content !== "object") return message;
  const data = event.content as {
    type?: string; content?: string; tool_calls?: ToolCall[]; tool_call_id?: string;
  };
  if (data.type === "ai") {
    const calls = [...(message.toolCall?.calls || [])];
    for (const incoming of data.tool_calls || []) {
      const index = calls.findIndex((call) => call.id === incoming.id);
      if (index < 0) calls.push(incoming);
      else calls[index] = { ...calls[index], ...incoming };
    }
    return {
      ...message,
      content: typeof data.content === "string" && data.content ? data.content : message.content,
      ...(calls.length ? { toolCall: { calls } } : {}),
    };
  }
  if (data.type === "tool") {
    const calls = (message.toolCall?.calls || []).map((call) =>
      call.id === data.tool_call_id ? { ...call, result: data.content || "" } : call,
    );
    return calls.length ? { ...message, toolCall: { calls } } : message;
  }
  return message;
}
