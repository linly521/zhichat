"""Offline helpers for handbook evidence, citations and grounded fallback answers."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
import re


@dataclass(frozen=True)
class EvidenceItem:
    source: str
    page: int | None
    text: str
    chunk_id: str | None = None


_ANSWER_LABEL = re.compile(r"\[([^\]\r\n]+)\]")
_CITATION_LABEL = re.compile(r"^(.*?)(?:[，,]\s*第\s*([1-9][0-9]*)\s*页)?$")
_FILENAME_EXTENSION = re.compile(r"\.[A-Za-z0-9_\u4e00-\u9fff]{1,12}$")
_MAX_SAFE_INTEGER = 2**53 - 1
# "The handbook does not say" is not a factual claim, so it needs no citation.
_MISSING_MARKERS = ("没有找到", "未找到", "没有相关", "未收录", "没有规定", "未规定", "没有明确")
_HANDBOOK_KEYWORDS = (
    "制度", "规定", "手册", "政策", "流程", "申请", "报销", "请假", "考勤",
    "加班", "调休", "年假", "病假", "事假", "丧假", "婚假", "产假", "陪产假",
    "哺乳", "工伤", "社保", "公积金", "薪资", "工资", "发薪", "绩效", "福利",
    "补贴", "出差", "差旅", "培训", "入职", "离职", "转正", "试用期", "合同",
    "保密", "门禁", "体检", "保险", "晋升", "调岗", "退休", "节假日", "放假",
)


def evidence_from_documents(documents) -> list[EvidenceItem]:
    """Adapt retrieved chunks without importing or invoking the retrieval stack."""
    items = []
    for document in documents:
        metadata = document.metadata or {}
        source = Path(str(metadata.get("source", "EmployeeHandbook.pdf")).replace("\\", "/")).name
        page = document.page
        visible_page = page + 1 if isinstance(page, int) and not isinstance(page, bool) and page >= 0 else None
        items.append(EvidenceItem(source, visible_page, document.text or "", document.id))
    return items


def _citation_label(source: str, page: int | None) -> str:
    return f"{source}，第{page}页" if page is not None else source


def format_passages(items: Sequence[EvidenceItem]) -> str:
    """Keep search_handbook's passage headers compatible with citation cards."""
    return "\n\n".join(f"[{_citation_label(item.source, item.page)}]\n{item.text}" for item in items)


def answer_citations(answer: str) -> list[tuple[str, int | None]]:
    """Parse and deduplicate references using the frontend's parseLabel rules."""
    citations = []
    seen = set()
    for label in _ANSWER_LABEL.findall(answer):
        match = _CITATION_LABEL.fullmatch(label.strip())
        if match is None:
            continue
        source = match[1].strip()
        page_text = match[2]
        if not source or (page_text is None and _FILENAME_EXTENSION.search(source) is None):
            continue
        # The frontend rejects pages outside JavaScript's safe integer range.
        if page_text is not None and (len(page_text) > 16 or int(page_text) > _MAX_SAFE_INTEGER):
            continue
        reference = (source, int(page_text) if page_text is not None else None)
        if reference not in seen:
            seen.add(reference)
            citations.append(reference)
    return citations


def citation_problems(answer: str, items: Sequence[EvidenceItem]) -> list[str]:
    """Require a source reference and check its exact source/page pair."""
    evidence = {(item.source, item.page) for item in items}
    citations = answer_citations(answer)
    problems = [
        f"引用了检索结果中不存在的来源：[{_citation_label(source, page)}]"
        for source, page in citations
        if (source, page) not in evidence
    ]
    if items and not citations and not declares_missing(answer):
        problems.append("回答没有标注来源")
    return problems


def declares_missing(answer: str) -> bool:
    """A plain "not in the handbook" answer makes no claim that needs a source."""
    return any(marker in answer for marker in _MISSING_MARKERS)


def strip_citations(answer: str) -> str:
    """Drop real source labels, leave ordinary bracketed prose untouched."""
    kept, cursor = [], 0
    for match in _ANSWER_LABEL.finditer(answer):
        label = match.group(1).strip()
        parsed = _CITATION_LABEL.fullmatch(label)
        source = parsed[1].strip() if parsed else ""
        has_page = bool(parsed and parsed[2])
        if not source or (has_page is False and _FILENAME_EXTENSION.search(source) is None):
            continue
        kept.append(answer[cursor:match.start()])
        cursor = match.end()
    kept.append(answer[cursor:])
    text = "".join(kept)
    # A removed label must not leave a floating space before punctuation.
    text = re.sub(r"\s+(?=[。，、；：！？）】》.!?,;:])", "", text)
    return re.sub(r"[ \t]+(?=\n|$)", "", text).strip()


def fallback_answer(items: Sequence[EvidenceItem]) -> str:
    """Quote at most the first two results, selecting the second on a new page."""
    if not items:
        return "手册中没有找到与这个问题相关的内容。可以换成手册里的说法再问一次，比如「年假 申请 流程」。"
    selected = [items[0]]
    if len(items) > 1 and items[1].page != items[0].page:
        selected.append(items[1])
    passages = []
    for item in selected:
        page_label = f"第{item.page}页" if item.page is not None else ""
        passages.append(f"根据《{item.source}》{page_label}的手册原文：\n\n> {item.text[:300]}")
    return "\n\n".join(passages) + "\n\n以上为检索到的原文摘录。"


def is_handbook_question(text: str) -> bool:
    """Recognize handbook topics through a conservative keyword heuristic."""
    normalized = text.strip().casefold()
    return bool(normalized) and any(keyword in normalized for keyword in _HANDBOOK_KEYWORDS)
