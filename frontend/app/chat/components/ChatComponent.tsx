"use client";

import React, { useEffect, useRef, useState } from "react";
import MessageInput from "./MessageInput";
import MessageBubble from "./MessageBubble";
import { useLayoutContext } from "../../layout-context";
import useScrollToBottom from "../hooks/useScrollToBottom";

export default function ChatComponent() {
  const [input, setInput] = useState("");
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const { currentThreadId, messages, ready, isStreaming, sendMessage, cancelStream } = useLayoutContext();

  useScrollToBottom(messagesEndRef, messages);
  useEffect(() => { setInput(""); }, [currentThreadId]);

  async function handleSend() {
    if (!ready || !input.trim() || isStreaming) return;
    const text = input;
    setInput("");
    await sendMessage(text);
  }

  return (
    <div className="h-full">
      <div className="chat-messages overflow-y-auto p-4 h-[calc(100vh-280px)]" aria-live="polite">
        {ready && messages.length === 0 && (
          <div className="flex flex-col justify-center items-center min-h-full text-gray-600 space-y-2">
            <div className="text-2xl font-medium">欢迎使用 智聊</div>
            <div className="text-base">可以直接输入你的问题，我会帮你解答。</div>
          </div>
        )}
        {messages.map((message) => <MessageBubble key={message.id} message={message} />)}
        <div ref={messagesEndRef} />
      </div>
      <MessageInput
        input={input}
        setInput={setInput}
        handleSend={handleSend}
        isStreaming={isStreaming}
        disabled={!ready}
        onCancel={cancelStream}
      />
    </div>
  );
}
