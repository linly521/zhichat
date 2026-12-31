"use client";

import React from "react";
import { Citation } from "../chat/types/chat.types";
import { Icon } from "./Icons";

export default function CitationCard({ citation, index }: { citation: Citation; index: number }) {
  return <details className="zc-chat-citation-entry">
    <summary className="zc-chat-citation">
    <div className="zc-chat-citation-icon"><Icon name="file" size={17} /></div>
    <div className="zc-chat-citation-content">
      <div className="zc-chat-citation-title"><span>{citation.source}</span><span className="zc-chat-citation-number">{index + 1}</span></div>
      <div className="zc-chat-citation-meta">{citation.page != null && <span>第 {citation.page} 页</span>}<span>{citation.referenced ? "回答引用" : "检索参考"}</span></div>
    </div>
    <Icon name="chevronDown" size={14}/>
    </summary>
    <div className="zc-chat-citation-excerpt">{citation.excerpt ? <p>{citation.excerpt}</p> : <p>这条引用未附带可展开的原文片段。</p>}</div>
  </details>;
}
