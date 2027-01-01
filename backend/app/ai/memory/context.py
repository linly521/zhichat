MEMORY_SYSTEM_HINT = (
    "记忆块可能不完整或已经过期，以用户当前说的话为准。记忆里没有的事不要假装记得。"
    "用户问你记不记得某件事时，只依据记忆块回答；没有相应内容就说明没有记录。"
)
MEMORY_HEADER = "【长期记忆（来自以往会话，可能已过期，以用户当前说法为准）】"
SUMMARY_HEADER = "【本次会话早期对话摘要】"


def build_memory_block(summary, memories, char_budget: int) -> str:
    if char_budget <= 0:
        return ""
    summary_text = summary.get("summary", "") if isinstance(summary, dict) else summary
    blocks = []
    if summary_text:
        blocks.append(f"{SUMMARY_HEADER}\n{summary_text}")
    lines = []
    for memory in sorted(memories, key=lambda item: str(item.get("created_at", "")), reverse=True):
        content = memory.get("content", "")
        if content:
            key = memory.get("key") or "记录"
            date = str(memory.get("created_at", ""))[:10]
            lines.append(f"- {key}：{content}（{date}）")
    if lines:
        blocks.append(f"{MEMORY_HEADER}\n" + "\n".join(lines))
    return "\n".join(blocks)[:char_budget]
