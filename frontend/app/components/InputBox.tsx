"use client";

import React, { useLayoutEffect, useRef } from "react";
import { Icon } from "./Icons";

interface InputBoxProps { input: string; setInput: (value: string) => void; handleSend: () => void; isStreaming: boolean; disabled?: boolean; onCancel: () => void; inputRef?: React.RefObject<HTMLTextAreaElement>; }

export default function InputBox({ input, setInput, handleSend, isStreaming, disabled, onCancel, inputRef }: InputBoxProps) {
  const localRef = useRef<HTMLTextAreaElement>(null);
  const fieldRef = inputRef || localRef;
  const composing = useRef(false);
  useLayoutEffect(() => {
    const field = fieldRef.current;
    if (!field) return;
    field.style.height = "0px";
    field.style.height = Math.min(Math.max(field.scrollHeight, 52), 180) + "px";
    field.style.overflowY = field.scrollHeight > 180 ? "auto" : "hidden";
  }, [input, fieldRef]);
  function send() {
    if (disabled || isStreaming || !input.trim()) return;
    handleSend();
    fieldRef.current?.focus();
  }
  return <div className="zc-chat-composer-wrap">
    <div className={`zc-chat-composer ${disabled ? "zc-chat-composer-disabled" : ""}`}>
      <textarea ref={fieldRef} rows={1} value={input} onChange={(event) => setInput(event.target.value)} placeholder={isStreaming ? "智聊正在回复…" : "输入你的问题，让灵感开始对话…"} aria-label="消息输入框" aria-describedby="zc-chat-input-hint" disabled={disabled} readOnly={isStreaming}
        onCompositionStart={() => { composing.current = true; }} onCompositionEnd={() => { composing.current = false; }}
        onKeyDown={(event) => {
          if (event.key !== "Enter" || composing.current || event.nativeEvent.isComposing || event.keyCode === 229) return;
          if (event.ctrlKey) {
            event.preventDefault();
            if (disabled || isStreaming) return;
            const field = event.currentTarget;
            const start = field.selectionStart;
            const end = field.selectionEnd;
            setInput(input.slice(0, start) + "\n" + input.slice(end));
            requestAnimationFrame(() => field.setSelectionRange(start + 1, start + 1));
            return;
          }
          if (event.shiftKey || event.altKey || event.metaKey) return;
          event.preventDefault();
          send();
        }} />
      <div className="zc-chat-composer-toolbar"><div className="zc-chat-composer-label"><span aria-hidden="true" /><span>{isStreaming ? "正在生成回答" : "随时准备，与你一起思考"}</span></div><button type="button" className={`zc-chat-send ${isStreaming ? "zc-chat-send-stop" : ""}`} aria-label={isStreaming ? "停止生成" : "发送消息"} title={isStreaming ? "停止生成" : "发送消息（Enter）"} onClick={isStreaming ? onCancel : send} disabled={disabled || (!isStreaming && !input.trim())}><Icon name={isStreaming ? "stop" : "send"} size={18} /><span>{isStreaming ? "停止" : "发送"}</span></button></div>
    </div>
    <div className="zc-chat-composer-footer"><span id="zc-chat-input-hint"><kbd>Enter</kbd> 发送<span className="zc-chat-footer-dot">·</span><kbd>Shift + Enter</kbd> 换行</span><span className="zc-chat-powered">让知识触手可及</span></div>
  </div>;
}
