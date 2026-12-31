"use client";

import React, { useEffect, useRef, useState } from "react";
import ReactMarkdown from "react-markdown";
import { Message } from "../chat/types/chat.types";
import { getMessageCitations } from "../chat/citations";
import { BrandMark, Icon } from "./Icons";
import CitationCard from "./CitationCard";
import CodeBlock from "./CodeBlock";

interface MessageBubbleProps { message: Message; canRegenerate?: boolean; onRegenerate?: () => void; }

export function MessageSkeleton() {
  return <div className="zc-chat-answer-skeleton" role="status" aria-label="正在思考"><span className="zc-chat-thinking">正在组织回答<span aria-hidden="true">…</span></span><i /><i /><i /></div>;
}

export default function MessageBubble({ message, canRegenerate, onRegenerate }: MessageBubbleProps) {
  const { type, content, toolCall, status } = message;
  const isUser = type === "user";
  const citations = isUser ? [] : getMessageCitations(message);
  const [copyState, setCopyState] = useState<"idle" | "copied" | "failed">("idle");
  const reset = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (reset.current) clearTimeout(reset.current); }, []);
  async function copy() {
    try { await navigator.clipboard.writeText(content); setCopyState("copied"); }
    catch { setCopyState("failed"); }
    if (reset.current) clearTimeout(reset.current);
    reset.current = setTimeout(() => setCopyState("idle"), 2000);
  }
  return <article className={`zc-chat-message ${isUser ? "zc-chat-message-user" : "zc-chat-message-ai"}`} aria-label={isUser ? "你的消息" : type === "tool" ? "工具消息" : "智聊的回复"}>
    <div className={`zc-chat-avatar ${isUser ? "zc-chat-avatar-user" : ""}`} aria-hidden="true">{isUser ? <Icon name="user" size={18} /> : <BrandMark size={20} />}</div>
    <div className="zc-chat-message-body">
      <div className="zc-chat-message-author">{isUser ? "你" : type === "tool" ? "工具" : "智聊"}{!isUser && <span>AI</span>}</div>
      <div className="zc-chat-bubble">
        {Array.isArray(toolCall?.calls) && toolCall.calls.length > 0 && <details className="zc-chat-tools">
          <summary><Icon name="sparkles" size={14} /><span>{status === "streaming" ? "正在查找相关信息" : "查看处理过程"}</span><Icon name="chevronDown" size={14} /></summary>
          <div>{toolCall.calls.map((call, index) => <details key={call.id || `${call.name}-${index}`} className="zc-chat-tool"><summary>{call.name || `工具 ${index + 1}`}<Icon name="chevronDown" size={13} /></summary><p className="zc-chat-tool-label">输入</p><pre>{JSON.stringify(call.args, null, 2)}</pre>{call.result && <><p className="zc-chat-tool-label">结果</p><pre>{call.result}</pre></>}</details>)}</div>
        </details>}
        {!isUser && status === "streaming" && !content ? <MessageSkeleton /> : isUser ? <div className="zc-chat-user-content">{content}</div> : <div className={`zc-chat-markdown ${status === "streaming" ? "zc-chat-markdown-streaming" : ""}`}>
          <ReactMarkdown skipHtml components={{
            pre: ({ children }) => {
              const block = React.Children.toArray(children).find((child): child is React.ReactElement<{ className?: string; children?: React.ReactNode }> => React.isValidElement(child));
              if (!block) return <pre>{children}</pre>;
              const language = /language-([\w+-]+)/.exec(block.props.className || "")?.[1];
              return <CodeBlock code={String(block.props.children ?? "").replace(/\n$/, "")} language={language} />;
            },
            code: ({ children }) => <code className="zc-chat-inline-code">{children}</code>,
            a: ({ href, children }) => <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>,
            img: ({ alt }) => <span className="zc-chat-image-label">[图片{alt ? `：${alt}` : ""}]</span>,
          }}>{content}</ReactMarkdown>
        </div>}
        {status === "stopped" && <p className="zc-chat-message-status">已停止生成</p>}
        {status === "error" && <p className="zc-chat-message-status zc-chat-message-error" role="alert">回复失败，请稍后重试。</p>}
        {citations.length > 0 && <details className="zc-chat-sources" open><summary><Icon name="book" size={15} /><span>参考来源</span><span className="zc-chat-source-count">{citations.length}</span><Icon name="chevronDown" size={14} /></summary><div className="zc-chat-citations">{citations.map((citation, index) => <CitationCard key={`${citation.id}-${index}`} citation={citation} index={index} />)}</div></details>}
      </div>
      {status !== "streaming" && (content || canRegenerate) && <div className="zc-chat-message-actions">
        {content && <button type="button" onClick={copy} title={copyState === "copied" ? "已复制" : isUser ? "复制消息" : "复制回复"} aria-label={copyState === "copied" ? "消息已复制" : isUser ? "复制消息" : "复制回复"}><Icon name={copyState === "copied" ? "check" : "copy"} size={15} /><span>{copyState === "copied" ? "已复制" : copyState === "failed" ? "复制失败" : "复制"}</span></button>}
        {!isUser && canRegenerate && <button type="button" onClick={onRegenerate} title="重新生成回复" aria-label="重新生成回复"><Icon name="refresh" size={15} /><span>重新生成</span></button>}
        <span className="zc-chat-sr-only" role="status">{copyState === "copied" ? "消息已复制" : copyState === "failed" ? "复制失败，请重试" : ""}</span>
      </div>}
    </div>
  </article>;
}
