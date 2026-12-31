"use client";

import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useLayoutContext } from "../layout-context";
import { BrandMark, Icon } from "./Icons";
import InputBox from "./InputBox";
import MessageBubble, { MessageSkeleton } from "./MessageBubble";
import "../chat/chat-components.css";

const suggestions = [
  { icon: "book", title: "从知识中找到答案", description: "快速理解文档，提炼关键信息", prompt: "请告诉我如何高效梳理一份文档的核心内容，并给出一个可复用的总结模板。", color: "indigo" },
  { icon: "pen", title: "让表达更进一步", description: "写作、润色，让想法清晰成文", prompt: "帮我起草一份项目进展周报，包含本周成果、遇到的问题和下周计划。", color: "cyan" },
  { icon: "lightbulb", title: "一起打开新思路", description: "探索可能性，激发更多好点子", prompt: "我想提升团队的日常协作效率，请帮我构思 5 个具体、容易落地的改进方法。", color: "amber" },
  { icon: "code", title: "解决一个技术问题", description: "解释代码，理清复杂的技术逻辑", prompt: "请用一个简单的 JavaScript 示例解释 async/await，并说明如何处理异步错误。", color: "green" },
];

export default function ChatWindow() {
  const { messages, currentThreadId, ready, isStreaming, sendMessage, cancelStream, agentId, regenerateMessage } = useLayoutContext();
  const [input, setInput] = useState("");
  const [showJump, setShowJump] = useState(false);
  const scroller = useRef<HTMLDivElement>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const pinned = useRef(true);
  const previousThread = useRef(currentThreadId);
  useEffect(() => { setInput(""); pinned.current = true; setShowJump(false); }, [currentThreadId]);
  // /chat -> /chat/[threadId] can remount the page after the first send.
  useEffect(() => { if (ready && currentThreadId) textarea.current?.focus({ preventScroll: true }); }, [ready, currentThreadId]);
  useLayoutEffect(() => {
    const container = scroller.current;
    if (!container) return;
    if (previousThread.current !== currentThreadId) { previousThread.current = currentThreadId; pinned.current = true; }
    if (pinned.current) container.scrollTop = container.scrollHeight;
  }, [messages, currentThreadId, ready]);
  function jumpToLatest() {
    pinned.current = true;
    setShowJump(false);
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }
  async function handleSend(value = input) {
    if (!ready || !value.trim() || isStreaming) return;
    setInput(""); pinned.current = true; setShowJump(false); textarea.current?.focus();
    await sendMessage(value.trim());
  }
  return <section className={`zc-chat ${messages.length ? "zc-chat-has-messages" : ""}`} aria-label="与智聊对话">
    <div className="zc-chat-scroll-wrap">
    <div ref={scroller} className="zc-chat-scroll" onScroll={() => {
      const container = scroller.current;
      if (!container) return;
      const nearBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 96;
      pinned.current = nearBottom; setShowJump(!nearBottom && messages.length > 0);
    }}>
      {!ready ? <div className="zc-chat-loading" aria-label="正在加载会话"><div className="zc-chat-loading-avatar" /><MessageSkeleton /></div> : messages.length === 0 ? <div className="zc-chat-welcome">
        <div className="zc-chat-welcome-brand"><BrandMark size={34} /><span className="zc-chat-brand-glint" /></div>
        <div className="zc-chat-welcome-eyebrow"><span /> 你的 AI 思考伙伴</div>
        <h1>你好，有什么可以帮你？</h1><p>从一个问题开始，让知识与灵感在这里发生。</p>
        <div className="zc-chat-suggestions" aria-label="试试这些问题">{suggestions.map((item) => <button type="button" key={item.title} className="zc-chat-suggestion" onClick={() => void handleSend(item.prompt)} disabled={isStreaming}><div className={`zc-chat-suggestion-icon zc-chat-suggestion-${item.color}`}><Icon name={item.icon} size={19} /></div><div><strong>{item.title}</strong><span>{item.description}</span></div><Icon name="arrowUpRight" size={16} className="zc-chat-suggestion-arrow" /></button>)}</div>
        <div className="zc-chat-welcome-note"><Icon name="sparkles" size={13} /><span>{agentId === "multi-agent-supervisor" ? "多个智能体，协同思考" : "连接知识，探索更多可能"}</span></div>
      </div> : <div className="zc-chat-transcript" role="log" aria-label="对话消息" aria-live="polite" aria-relevant="additions text" aria-busy={isStreaming}>
        <div className="zc-chat-conversation-start"><span /> 对话从这里开始 <span /></div>
        {messages.map((message, index) => <MessageBubble key={message.id} message={message} canRegenerate={message.type === "ai" && index === messages.length - 1 && !isStreaming} onRegenerate={() => { pinned.current = true; void regenerateMessage(message.id); }} />)}
      </div>}
    </div>
    {showJump && <button className="zc-chat-jump" type="button" onClick={jumpToLatest}><Icon name="arrowDown" size={15} />回到最新消息</button>}
    </div>
    <InputBox input={input} setInput={setInput} handleSend={() => void handleSend()} isStreaming={isStreaming} disabled={!ready} onCancel={cancelStream} inputRef={textarea} />
  </section>;
}
