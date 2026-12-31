"use client";
import { Icon } from "./Icons";

export const ASSISTANTS = [
  { id: "general-assistant", name: "通用助手", detail: "日常问答与灵感探索", icon: "sparkles" },
  { id: "math-assistant", name: "数学专家", detail: "推导计算与解题思路", icon: "lightbulb" },
  { id: "code-assistant", name: "编程专家", detail: "代码编写与问题排查", icon: "code" },
  { id: "oa-assistant", name: "知识助手", detail: "制度手册与组织信息", icon: "building" },
];

export default function AgentSwitcher({ value, onChange, disabled }: { value: string; onChange: (value: string) => void; disabled?: boolean }) {
  const current = ASSISTANTS.find(item => item.id === value);
  return <div className="zc-agent-switcher"><span className="zc-agent-symbol"><Icon name={current?.icon || "sparkles"}/></span><div><label className="zc-sr-only" htmlFor="agent-switcher">切换助手</label><div className="zc-agent-select"><select id="agent-switcher" value={value} onChange={event => onChange(event.target.value)} disabled={disabled}>{ASSISTANTS.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}{!current && <option value={value}>协作助手</option>}</select><Icon name="chevronDown" size={15}/></div><span className="zc-agent-description">{current?.detail || "多位专家协同思考"}</span></div></div>;
}
