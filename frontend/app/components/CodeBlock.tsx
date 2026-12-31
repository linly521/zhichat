"use client";

import React, { useEffect, useRef, useState } from "react";
import { Icon } from "./Icons";

interface CodeBlockProps { code: string; language?: string; }

// Keep every token as a React text node; model output never becomes HTML.
function highlight(code: string, language: string) {
  if (!/^(javascript|js|jsx|typescript|ts|tsx|json|python|py|bash|sh|shell|css|html|xml|sql|java|c|cpp|go|rust|ruby|yaml|yml)$/i.test(language)) return code;
  const pattern = /(\/\*[\s\S]*?\*\/|\/\/[^\n]*|(?:^|\n)[ \t]*#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`|\b(?:const|let|var|function|return|import|export|from|default|if|else|for|while|async|await|class|new|try|catch|throw|def|print|in|is|not|and|or|with|as|pass|None|True|False|true|false|null|undefined|SELECT|FROM|WHERE|JOIN|ON|AS|INSERT|INTO|VALUES|UPDATE|SET|DELETE)\b|\b\d+(?:\.\d+)?\b)/g;
  const nodes: React.ReactNode[] = [];
  let cursor = 0;
  let match: RegExpExecArray | null;
  while ((match = pattern.exec(code))) {
    if (match.index > cursor) nodes.push(code.slice(cursor, match.index));
    const token = match[0];
    const kind = /^\s*(\/\/|\/\*|#)/.test(token) ? "comment" : /^["'`]/.test(token) ? "string" : /^\d/.test(token) ? "number" : "keyword";
    nodes.push(<span key={match.index} className={`zc-chat-token-${kind}`}>{token}</span>);
    cursor = match.index + token.length;
  }
  if (cursor < code.length) nodes.push(code.slice(cursor));
  return nodes;
}

export default function CodeBlock({ code, language = "text" }: CodeBlockProps) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  const reset = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(() => () => { if (reset.current) clearTimeout(reset.current); }, []);
  async function copy() {
    try { await navigator.clipboard.writeText(code); setCopied(true); setFailed(false); }
    catch { setFailed(true); }
    if (reset.current) clearTimeout(reset.current);
    reset.current = setTimeout(() => { setCopied(false); setFailed(false); }, 2000);
  }
  return <div className="zc-chat-code-block">
    <div className="zc-chat-code-header"><span>{language.slice(0, 24)}</span><button type="button" onClick={copy} aria-label={copied ? "代码已复制" : "复制代码"}><Icon name={copied ? "check" : "copy"} size={14} /><span aria-live="polite">{copied ? "已复制" : failed ? "复制失败，请重试" : "复制代码"}</span></button></div>
    <pre tabIndex={0} aria-label={`${language} 代码`}><code>{highlight(code, language)}</code></pre>
  </div>;
}
