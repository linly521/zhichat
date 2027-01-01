"""Offline evidence extraction, citation checks and grounding settings tests."""

from dataclasses import FrozenInstanceError
import importlib
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from pydantic import ValidationError


BACKEND = Path(__file__).resolve().parents[1]
APP_PATH = str(BACKEND / "app")
APP_PATH_INSERTED = APP_PATH not in sys.path
if APP_PATH_INSERTED:
    sys.path.insert(0, APP_PATH)


def tearDownModule():
    if APP_PATH_INSERTED:
        sys.path.remove(APP_PATH)


class GroundingTests(unittest.TestCase):
    def setUp(self):
        self.grounding = importlib.import_module("ai.rag.grounding")
        self.EvidenceItem = self.grounding.EvidenceItem
        self.offline = patch(
            "socket.getaddrinfo", side_effect=AssertionError("Grounding tests must stay offline"),
        )
        self.offline.start()
        self.addCleanup(self.offline.stop)
        self.item = self.EvidenceItem("EmployeeHandbook.pdf", 16, "直系亲属去世可享受五天带薪丧假。", "chunk-15")

    def test_evidence_is_frozen_and_chunk_id_defaults_to_none(self):
        item = self.EvidenceItem("EmployeeHandbook.pdf", None, "原文")
        self.assertIsNone(item.chunk_id)
        with self.assertRaises(FrozenInstanceError):
            item.page = 3

    def test_evidence_converts_zero_based_pages_and_preserves_chunk_id(self):
        for raw_page, expected_page in ((0, 1), (15, 16)):
            with self.subTest(page=raw_page):
                document = SimpleNamespace(
                    text=self.item.text, metadata={"source": "EmployeeHandbook.pdf"},
                    page=raw_page, id="chunk-15",
                )
                self.assertEqual(
                    self.grounding.evidence_from_documents([document]),
                    [self.EvidenceItem("EmployeeHandbook.pdf", expected_page, self.item.text, "chunk-15")],
                )

    def test_evidence_rejects_invalid_page_types_and_values(self):
        for page in (None, -1, True, False, "15", 1.5):
            with self.subTest(page=page):
                document = SimpleNamespace(text="原文", metadata={}, page=page, id="chunk")
                self.assertIsNone(self.grounding.evidence_from_documents([document])[0].page)

    def test_evidence_normalizes_windows_source_to_filename(self):
        document = SimpleNamespace(
            text="原文", metadata={"source": r"C:\company\手册\EmployeeHandbook.pdf"},
            page=15, id="chunk",
        )
        self.assertEqual(
            self.grounding.evidence_from_documents([document])[0].source, "EmployeeHandbook.pdf",
        )

    def test_evidence_accepts_missing_metadata_and_empty_text(self):
        for metadata in (None, {}):
            with self.subTest(metadata=metadata):
                document = SimpleNamespace(text=None, metadata=metadata, page=None, id="chunk")
                self.assertEqual(
                    self.grounding.evidence_from_documents([document]),
                    [self.EvidenceItem("EmployeeHandbook.pdf", None, "", "chunk")],
                )

    def test_evidence_uses_document_page_instead_of_metadata_page(self):
        document = SimpleNamespace(text="原文", metadata={"page": 99}, page=15, id="chunk")
        self.assertEqual(self.grounding.evidence_from_documents([document])[0].page, 16)

    def test_evidence_empty_documents(self):
        self.assertEqual(self.grounding.evidence_from_documents([]), [])

    def test_format_passages_matches_tool_headers_and_spacing(self):
        items = [self.item, self.EvidenceItem("Benefits.txt", None, "第一行\n第二行")]
        self.assertEqual(
            self.grounding.format_passages(items),
            "[EmployeeHandbook.pdf，第16页]\n直系亲属去世可享受五天带薪丧假。"
            "\n\n[Benefits.txt]\n第一行\n第二行",
        )

    def test_format_passages_empty_items(self):
        self.assertEqual(self.grounding.format_passages([]), "")

    def test_answer_citations_accepts_chinese_and_ascii_page_labels(self):
        for label in ("[EmployeeHandbook.pdf，第16页]", "[EmployeeHandbook.pdf, 第 16 页]"):
            with self.subTest(label=label):
                self.assertEqual(
                    self.grounding.answer_citations(f"可以申请五天丧假。{label}"),
                    [("EmployeeHandbook.pdf", 16)],
                )

    def test_answer_citations_accepts_filenames_without_pages(self):
        self.assertEqual(
            self.grounding.answer_citations("请见 [ EmployeeHandbook.pdf ] 和 [规章.手册]。"),
            [("EmployeeHandbook.pdf", None), ("规章.手册", None)],
        )

    def test_answer_citations_accepts_source_names_with_page_without_extension(self):
        self.assertEqual(
            self.grounding.answer_citations("[员工手册，第16页]"), [("员工手册", 16)],
        )

    def test_answer_citations_discards_prose_and_malformed_labels(self):
        self.assertEqual(
            self.grounding.answer_citations(
                "[注意] [普通说明] [] [，第16页] [EmployeeHandbook.pdf，第0页] "
                "[EmployeeHandbook.pdf，第-1页] [EmployeeHandbook.pdf，\n第16页]"
            ),
            [],
        )

    def test_answer_citations_deduplicates_normalized_labels_in_order(self):
        self.assertEqual(
            self.grounding.answer_citations(
                "[Benefits.txt] [EmployeeHandbook.pdf，第16页] "
                "[Benefits.txt] [EmployeeHandbook.pdf, 第 16 页] [EmployeeHandbook.pdf]"
            ),
            [("Benefits.txt", None), ("EmployeeHandbook.pdf", 16), ("EmployeeHandbook.pdf", None)],
        )

    def test_answer_citations_matches_frontend_safe_integer_limit(self):
        self.assertEqual(
            self.grounding.answer_citations(
                "[EmployeeHandbook.pdf，第9007199254740991页] "
                "[EmployeeHandbook.pdf，第9007199254740992页]"
            ),
            [("EmployeeHandbook.pdf", 9007199254740991)],
        )

    def test_citation_problems_accepts_all_matching_sources_and_pages(self):
        other = self.EvidenceItem("Benefits.txt", None, "福利")
        self.assertEqual(
            self.grounding.citation_problems(
                "五天。[EmployeeHandbook.pdf，第16页] 另见 [Benefits.txt]", [self.item, other],
            ),
            [],
        )

    def test_citation_problems_reports_wrong_page_once(self):
        self.assertEqual(
            self.grounding.citation_problems(
                "三天。[EmployeeHandbook.pdf，第24页] [EmployeeHandbook.pdf, 第 24 页]", [self.item],
            ),
            ["引用了检索结果中不存在的来源：[EmployeeHandbook.pdf，第24页]"],
        )

    def test_citation_problems_reports_missing_citations(self):
        for answer in ("可请五天丧假。", "[注意] 可请五天丧假。", ""):
            with self.subTest(answer=answer):
                self.assertEqual(
                    self.grounding.citation_problems(answer, [self.item]), ["回答没有标注来源"],
                )

    def test_citation_problems_reports_every_source_when_evidence_is_empty(self):
        self.assertEqual(
            self.grounding.citation_problems("[EmployeeHandbook.pdf，第16页] [Benefits.txt]", []),
            [
                "引用了检索结果中不存在的来源：[EmployeeHandbook.pdf，第16页]",
                "引用了检索结果中不存在的来源：[Benefits.txt]",
            ],
        )

    def test_citation_problems_matches_source_and_page_as_a_pair(self):
        self.assertEqual(
            self.grounding.citation_problems("[EmployeeHandbook.pdf] [Other.pdf，第16页]", [self.item]),
            [
                "引用了检索结果中不存在的来源：[EmployeeHandbook.pdf]",
                "引用了检索结果中不存在的来源：[Other.pdf，第16页]",
            ],
        )

    def test_citation_problems_allows_missing_answer_without_sources(self):
        for answer in (
            "手册中没有找到关于产假天数的规定，可以改问 parental leave。",
            "未找到相关原文，建议换个关键词或咨询 HR。",
        ):
            with self.subTest(answer=answer):
                self.assertEqual(self.grounding.citation_problems(answer, [self.item]), [])

    def test_citation_problems_still_flags_sourced_claims_with_unknown_source(self):
        self.assertEqual(
            self.grounding.citation_problems(
                "手册中没有找到相关规定。[EmployeeHandbook.pdf，第24页]", [self.item],
            ),
            ["引用了检索结果中不存在的来源：[EmployeeHandbook.pdf，第24页]"],
        )

    def test_strip_citations_removes_source_labels_only(self):
        self.assertEqual(
            self.grounding.strip_citations(
                "手册中未找到相关原文 [EmployeeHandbook.pdf，第17页]。[注意] 请换关键词。"
            ),
            "手册中未找到相关原文。[注意] 请换关键词。",
        )

    def test_citation_problems_empty_evidence_without_citations_is_valid(self):
        self.assertEqual(self.grounding.citation_problems("未找到相关原文。[注意]", []), [])

    def test_fallback_answer_without_evidence(self):
        self.assertEqual(
            self.grounding.fallback_answer([]),
            "手册中没有找到与这个问题相关的内容。可以换成手册里的说法再问一次，比如「年假 申请 流程」。",
        )

    def test_fallback_answer_quotes_first_passage_with_visible_page(self):
        self.assertEqual(
            self.grounding.fallback_answer([self.item]),
            "根据《EmployeeHandbook.pdf》第16页的手册原文：\n\n"
            "> 直系亲属去世可享受五天带薪丧假。\n\n以上为检索到的原文摘录。",
        )

    def test_fallback_answer_omits_unknown_page_and_truncates_at_300_characters(self):
        item = self.EvidenceItem("Benefits.txt", None, "福" * 301)
        self.assertEqual(
            self.grounding.fallback_answer([item]),
            f"根据《Benefits.txt》的手册原文：\n\n> {'福' * 300}\n\n以上为检索到的原文摘录。",
        )

    def test_fallback_answer_includes_second_passage_on_a_different_page(self):
        other = self.EvidenceItem("EmployeeHandbook.pdf", 17, "请先向直属主管申请。")
        third = self.EvidenceItem("EmployeeHandbook.pdf", 18, "不应包含第三条。")
        self.assertEqual(
            self.grounding.fallback_answer([self.item, other, third]),
            "根据《EmployeeHandbook.pdf》第16页的手册原文：\n\n"
            "> 直系亲属去世可享受五天带薪丧假。\n\n"
            "根据《EmployeeHandbook.pdf》第17页的手册原文：\n\n"
            "> 请先向直属主管申请。\n\n以上为检索到的原文摘录。",
        )

    def test_fallback_answer_skips_second_passage_on_same_page(self):
        for page in (16, None):
            with self.subTest(page=page):
                first = self.EvidenceItem("EmployeeHandbook.pdf", page, "第一条原文")
                second = self.EvidenceItem("Benefits.txt", page, "不应包含第二条")
                third = self.EvidenceItem("EmployeeHandbook.pdf", 18, "不应包含第三条")
                self.assertEqual(
                    self.grounding.fallback_answer([first, second, third]),
                    self.grounding.fallback_answer([first]),
                )

    def test_is_handbook_question_recognizes_requested_examples(self):
        for text in (
            "直系亲属去世可以请几天丧假？", "年假有多少天？", "报销流程是什么？",
            "加班可以调休吗？", "社保怎么缴纳？", "试用期转正有什么要求？",
        ):
            with self.subTest(text=text):
                self.assertTrue(self.grounding.is_handbook_question(text))

    def test_is_handbook_question_covers_all_required_keywords(self):
        keywords = (
            "制度 规定 手册 政策 流程 申请 报销 请假 考勤 加班 调休 年假 病假 事假 丧假 婚假 "
            "产假 陪产假 哺乳 工伤 社保 公积金 薪资 工资 发薪 绩效 福利 补贴 出差 差旅 培训 "
            "入职 离职 转正 试用期 合同 保密 门禁 体检 保险 晋升 调岗 退休 节假日 放假"
        ).split()
        for keyword in keywords:
            with self.subTest(keyword=keyword):
                self.assertTrue(self.grounding.is_handbook_question(f"  {keyword}\n"))

    def test_is_handbook_question_rejects_unrelated_and_empty_text(self):
        for text in ("你好", "你是谁", "张伟在哪个部门", "帮我写个 Python 函数", "", " \t\n"):
            with self.subTest(text=text):
                self.assertFalse(self.grounding.is_handbook_question(text))


class GroundingSettingsTests(unittest.TestCase):
    def setUp(self):
        # Import after discovery has prepared the other suites' disposable settings.
        self.Settings = importlib.import_module("core.config").Settings
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_grounding_settings_defaults(self):
        settings = self.Settings(_env_file=None)
        self.assertTrue(settings.GROUNDING_ENABLED)
        self.assertEqual(settings.GROUNDING_MAX_RETRY, 1)
        self.assertEqual(settings.GROUNDING_MIN_EVIDENCE, 1)

    def test_grounding_settings_allow_disabling_and_range_boundaries(self):
        for retry, minimum in ((0, 0), (2, 4)):
            with self.subTest(retry=retry, minimum=minimum):
                settings = self.Settings(
                    _env_file=None, GROUNDING_ENABLED=False,
                    GROUNDING_MAX_RETRY=retry, GROUNDING_MIN_EVIDENCE=minimum,
                )
                self.assertFalse(settings.GROUNDING_ENABLED)
                self.assertEqual(settings.GROUNDING_MAX_RETRY, retry)
                self.assertEqual(settings.GROUNDING_MIN_EVIDENCE, minimum)

    def test_grounding_settings_reject_retry_outside_zero_to_two(self):
        for retry in (-1, 3):
            with self.subTest(retry=retry), self.assertRaises(ValidationError):
                self.Settings(_env_file=None, GROUNDING_MAX_RETRY=retry)

    def test_grounding_settings_reject_minimum_evidence_outside_zero_to_four(self):
        for minimum in (-1, 5):
            with self.subTest(minimum=minimum), self.assertRaises(ValidationError):
                self.Settings(_env_file=None, GROUNDING_MIN_EVIDENCE=minimum)


if __name__ == "__main__":
    unittest.main()
