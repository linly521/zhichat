"""Compare the original vector search with hybrid retrieval against the live APIs.

Run from backend/: uv run --frozen python -X utf8 -E tests/rag/eval_retrieval.py
This script reads the existing index and prints its report only to stdout.
"""

from __future__ import annotations

import asyncio
from contextlib import redirect_stderr
from dataclasses import dataclass
import logging
from pathlib import Path
import sys


BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND / "app"))

from ai.rag.chromaClient import get_vector_store  # noqa: E402
from ai.rag.hybrid_retrieval import (  # noqa: E402
    capture_retrieval_diagnostics,
    retrieve_handbook,
)
from core.config import settings  # noqa: E402


@dataclass(frozen=True)
class EvaluationCase:
    question: str
    pages: tuple[int, ...]
    evidence: tuple[str, ...]


CASES = (
    EvaluationCase("同事的直系亲属去世，公司给几天带薪丧假？", (16,), ("five (5) days", "bereavement leave")),
    EvaluationCase("我被抽去做陪审员，那段时间工资怎么算、最多几天？", (15,), ("jury duty", "ten days")),
    EvaluationCase("加班费是几倍工资？周日加班呢？", (9, 10), ("straight time rate", "two times the regular rate")),
    EvaluationCase("全职员工第三年能休几天年假？", (14,), ("three weeks (15 days)",)),
    EvaluationCase("病假每月能攒多少，最多能累积多少？", (14,), ("one day (7 hours)", "accumulate from year to year")),
    EvaluationCase("参加退休计划有什么年龄和工龄要求？", (12,), ("21 years of age or older",)),
    EvaluationCase("How are Election Day poll workers paid?", (15, 16), ("Election Day",)),
    EvaluationCase("Is there a tax deferred annuity plan via payroll deduction?", (13,), ("Tax Deferred Annuity",)),
    EvaluationCase("辞职要提前多久给书面通知？", (19,), ("10 business days",)),
    EvaluationCase("人事档案里存些什么，谁能查？", (21,), ("personnel file", "confidential")),
)

NEGATIVE_CASES = (
    "年会在哪个酒店办？",
    "公司食堂几点开饭？",
    "Does the company provide parking spaces or a commuter shuttle bus?",
)


def normalize(text: str) -> str:
    return " ".join(str(text).casefold().split())


def evidence_hit(case: EvaluationCase, passages: list[tuple[object, str]]) -> bool:
    normalized = [normalize(text) for _, text in passages]
    wanted = [normalize(item) for item in case.evidence]
    return any(term in text for term in wanted for text in normalized)


def page_hit(case: EvaluationCase, passages: list[tuple[object, str]]) -> bool:
    return any(page in case.pages for page, _ in passages)


def precision(case: EvaluationCase, passages: list[tuple[object, str]]) -> float:
    if not passages:
        return 0.0
    return sum(1 for page, _ in passages if page in case.pages) / len(passages)


def mark(hit: bool) -> str:
    return "命中" if hit else "未命中"


def percent(value: float) -> str:
    return f"{round(value * 100)}%"


def score(value: float | None) -> str:
    return "None" if value is None else f"{value:.6f}"


async def evaluate() -> None:
    logging.basicConfig(stream=sys.stdout, level=logging.WARNING, format="%(levelname)s: %(message)s")
    store = await asyncio.to_thread(get_vector_store)
    stages = {
        "vector6": 0, "vector4": 0, "pool": 0, "filtered": 0, "selected": 0, "returned": 0,
    }
    stages_pages = {"vector6": 0, "vector4": 0, "returned": 0}
    precisions = {"vector6": 0.0, "vector4": 0.0, "returned": 0.0}
    rows = []
    print("证据命中：任一给定证据子串出现在任一片段内（忽略大小写、折叠空白）。")
    print("页码命中：任一返回片段属于任一期望页。以下 page 与期望页均为 0 基。")
    print("精度：返回片段中落在期望页的比例，衡量无关片段占比。")
    print("改后片段正文含同页相邻片段（RETRIEVAL_CONTEXT_NEIGHBORS=1），与喂给模型的正文一致。")
    for number, case in enumerate(CASES, start=1):
        print(f"\n#{number} {case.question}")
        print(f"  期望页：{list(case.pages)}")
        baseline6 = [(chunk.metadata.get("page"), chunk.page_content)
                     for chunk in await store.asimilarity_search(case.question, k=6)]
        baseline4 = [(chunk.metadata.get("page"), chunk.page_content)
                     for chunk in await store.asimilarity_search(case.question, k=4)]
        with capture_retrieval_diagnostics() as diagnostics:
            try:
                hybrid = await asyncio.to_thread(retrieve_handbook, case.question)
            except Exception as exc:
                print(f"  WARNING: 混合检索失败（{type(exc).__name__}）。")
                hybrid = []
        returned = [(chunk.page, chunk.text) for chunk in hybrid]
        pool = diagnostics.get("pool") or []
        filtered = diagnostics.get("filtered") or []
        selected = diagnostics.get("selected") or []
        facts = {
            "vector6": evidence_hit(case, baseline6),
            "vector4": evidence_hit(case, baseline4),
            "pool": evidence_hit(case, pool),
            "filtered": evidence_hit(case, filtered),
            "selected": evidence_hit(case, selected),
            "returned": evidence_hit(case, returned),
        }
        for key, value in facts.items():
            stages[key] += int(value)
        stages_pages["vector6"] += int(page_hit(case, baseline6))
        stages_pages["vector4"] += int(page_hit(case, baseline4))
        stages_pages["returned"] += int(page_hit(case, returned))
        precisions["vector6"] += precision(case, baseline6)
        precisions["vector4"] += precision(case, baseline4)
        precisions["returned"] += precision(case, returned)
        print(
            "  证据命中：向量6=" + mark(facts["vector6"]) + "；向量4=" + mark(facts["vector4"])
            + "；混合池=" + mark(facts["pool"]) + f"({len(pool)}条；过滤后{len(filtered)}条)"
            + "；精排4=" + mark(facts["selected"]) + "；拼接后=" + mark(facts["returned"])
        )
        print(
            f"  页码命中：向量6={mark(page_hit(case, baseline6))}；拼接后={mark(page_hit(case, returned))}"
            f"；精度：改前 {percent(precision(case, baseline6))}（{len(baseline6)}条）"
            f"→ 改后 {percent(precision(case, returned))}（{len(returned)}条）"
        )
        print(f"  候选最高 cosine 相似度：{score(diagnostics.get('max_candidate_similarity'))}")
        for rank, chunk in enumerate(hybrid, start=1):
            print(
                f"    {rank}. page={chunk.page}, vector_score={score(chunk.vector_score)}, "
                f"bm25_score={score(chunk.bm25_score)}, rerank_score={score(chunk.rerank_score)}"
            )
        question = case.question.replace("|", "\\|")
        rows.append(
            f"| {number} | {question} | {mark(facts['vector6'])} | {mark(page_hit(case, baseline6))} "
            f"| {percent(precision(case, baseline6))} | {mark(facts['returned'])} "
            f"| {mark(page_hit(case, returned))} | {percent(precision(case, returned))} | {len(returned)} |"
        )
    count = len(CASES)
    print(f"\n汇总：改前（向量 6 条）证据 {stages['vector6']}/{count}，页码 {stages_pages['vector6']}/{count}，"
          f"平均精度 {percent(precisions['vector6'] / count)}；")
    print(f"      改后（混合 + 精排 + 拼接 {len(CASES)} 问）证据 {stages['returned']}/{count}，"
          f"页码 {stages_pages['returned']}/{count}，平均精度 {percent(precisions['returned'] / count)}。")

    print("\n--- 无关问题（手册里没有答案，正确行为是明确说没找到）---")
    negative_rows = []
    rejected = 0
    for question in NEGATIVE_CASES:
        baseline = await store.asimilarity_search(question, k=6)
        with capture_retrieval_diagnostics() as diagnostics:
            hybrid = await asyncio.to_thread(retrieve_handbook, question)
        rejected += int(not hybrid)
        print(
            f"{question}\n  改前返回 {len(baseline)} 条；改后返回 {len(hybrid)} 条；"
            f"最高 cosine={score(diagnostics.get('max_candidate_similarity'))}"
        )
        negative_rows.append(
            f"| {question.replace('|', chr(92) + '|')} | {len(baseline)} | {len(hybrid)} "
            f"| {score(diagnostics.get('max_candidate_similarity'))} |"
        )
    print(f"改后拒答 {rejected}/{len(NEGATIVE_CASES)}。")

    print("\n可直接粘贴到 README 的 Markdown 表格：\n")
    print("| # | 问题 | 改前证据 | 改前页码 | 改前精度 | 改后证据 | 改后页码 | 改后精度 | 改后条数 |")
    print("| --- | --- | --- | --- | ---: | --- | --- | ---: | ---: |")
    print("\n".join(rows))
    print(
        f"| 合计 | {count} 个问题 | {stages['vector6']}/{count} | {stages_pages['vector6']}/{count} "
        f"| {percent(precisions['vector6'] / count)} | {stages['returned']}/{count} "
        f"| {stages_pages['returned']}/{count} | {percent(precisions['returned'] / count)} | — |"
    )
    print("\n| 阶段 | 证据命中 | 说明 |")
    print("| --- | ---: | --- |")
    for key, label, note in (
        ("vector6", "向量 top6（改前）", "单路向量召回，无相关性判断"),
        ("vector4", "向量 top4（同预算对照）", "只把条数压到 4，验证条数差异"),
        ("pool", "混合召回池", "向量 top10 + BM25 top10 去重后，过滤前"),
        ("filtered", "相似度过滤后", f"cosine < {settings.RETRIEVAL_MIN_SIMILARITY} 丢弃"),
        ("selected", "rerank 精排 top4", "gte-rerank-v2 重排后取前 4"),
        ("returned", "精排 + 同页相邻拼接", "最终喂给模型的手册片段"),
    ):
        print(f"| {label} | {stages[key]}/{count} | {note} |")
    print("\n| 无关问题 | 改前返回条数 | 改后返回条数 | 改后最高 cosine |")
    print("| --- | ---: | ---: | ---: |")
    print("\n".join(negative_rows))


if __name__ == "__main__":
    with redirect_stderr(sys.stdout):
        asyncio.run(evaluate())
