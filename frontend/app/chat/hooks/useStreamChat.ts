"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { message as toast } from "antd";
import { v4 as uuidv4 } from "uuid";
import { Message } from "../types/chat.types";
import { applyChatEvent, readChatStream } from "../stream";
import { apiUrl } from "../storage";

type UpdateMessages = (threadId: string, update: (messages: Message[]) => Message[]) => void;
interface ActiveRequest {
  threadId: string;
  messageId: string;
  controller: AbortController;
}

/** Lives in the root provider so a first-send route change preserves the request. */
export function useStreamChat(updateMessages: UpdateMessages) {
  const active = useRef<ActiveRequest | null>(null);
  const [streamingThreadId, setStreamingThreadId] = useState<string | null>(null);

  const cancel = useCallback(() => {
    const request = active.current;
    if (!request) return;
    active.current = null;
    request.controller.abort();
    updateMessages(request.threadId, (messages) => messages.map((item) =>
      item.id === request.messageId ? { ...item, status: "stopped" } : item));
    setStreamingThreadId(null);
  }, [updateMessages]);

  useEffect(() => () => { active.current?.controller.abort(); }, []);

  const handleStream = useCallback(async (input: string, threadId: string, agentId: string) => {
    if (!input.trim() || active.current) return;
    const request: ActiveRequest = { threadId, messageId: uuidv4(), controller: new AbortController() };
    active.current = request;
    setStreamingThreadId(threadId);
    updateMessages(threadId, (messages) => [
      ...messages,
      { id: uuidv4(), type: "user", content: input },
      { id: request.messageId, type: "ai", content: "", status: "streaming" },
    ]);
    try {
      const response = await fetch(apiUrl("/chat/stream"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ thread_id: threadId, message: input, agent_id: agentId }),
        signal: request.controller.signal,
      });
      await readChatStream(response, (event) => {
        if (active.current !== request || request.controller.signal.aborted) return;
        updateMessages(threadId, (messages) => messages.map((item) =>
          item.id === request.messageId ? applyChatEvent(item, event) : item));
      }, request.controller.signal);
      if (active.current === request) {
        updateMessages(threadId, (messages) => messages.map((item) =>
          item.id === request.messageId ? { ...item, status: "complete" } : item));
      }
    } catch (error) {
      if (active.current !== request || request.controller.signal.aborted) return;
      const detail = error instanceof Error ? error.message : "请求失败，请重试。";
      updateMessages(threadId, (messages) => messages.map((item) =>
        item.id === request.messageId ? { ...item, content: item.content || detail, status: "error" } : item));
      void toast.error(detail);
    } finally {
      // An older cancelled request must never clear a newer request's loading state.
      if (active.current === request) {
        active.current = null;
        setStreamingThreadId(null);
      }
    }
  }, [updateMessages]);

  return { handleStream, cancel, streamingThreadId };
}
