"""Offline argument-validation, tool-result, retry, and metrics regressions."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from datetime import date
import importlib
import json
import sys
from types import SimpleNamespace
from typing import Annotated
import unittest
from unittest.mock import AsyncMock, Mock, patch

# Reuse the disposable environment before importing application modules.
_test_environment = (
    sys.modules.get("test_regressions")
    or sys.modules.get("tests.test_regressions")
    or importlib.import_module("tests.test_regressions")
)

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel, BeforeValidator, ConfigDict
from sqlalchemy.exc import MultipleResultsFound

from ai.rag.hybrid_retrieval import RetrievedChunk
from ai.tools import metrics, oa_tools
from ai.tools.retry import MAX_FORMAT_RETRIES, ToolRetryTracker, retry_tracker
from ai.tools.validation import (
    EmployeeQuery, HandbookQuery, parse_date, parse_id, parse_phone, validate_args,
)
from db.repository.employee_repo import EmployeeRepository


class ValidationTests(unittest.TestCase):
    def test_employee_values_are_validated_and_normalized(self):
        parsed, errors = validate_args(EmployeeQuery, {
            "user_name": "  张三  ", "employee_no": "A_001-2",
            "employee_id": "12", "email": "name@company.com",
        })
        self.assertEqual(errors, [])
        self.assertEqual(parsed.user_name, "张三")
        self.assertEqual(parsed.employee_id, 12)
        self.assertEqual(parsed.email, "name@company.com")
        self.assertIs(type(parsed.employee_id), int)

    def test_id_accepts_only_positive_integers_or_digit_strings(self):
        for value in (12, "12", "0012"):
            with self.subTest(valid=value):
                self.assertEqual(parse_id(value), 12)
        for value in ("abc", "12.5", "-12", -12, 0, "0", True, 12.0, None, " 12", "１２"):
            with self.subTest(invalid=value):
                parsed, errors = validate_args(EmployeeQuery, {"user_name": "张三", "employee_id": value})
                if value is None:
                    self.assertEqual(errors, [])
                    self.assertIsNone(parsed.employee_id)
                    with self.assertRaises(ValueError):
                        parse_id(value)
                    continue
                self.assertIsNone(parsed)
                self.assertEqual(errors[0].field, "employee_id")
                self.assertEqual(errors[0].received, value)
                self.assertIn("正整数", errors[0].expected)
                self.assertIn("请修正后重试", errors[0].message)

    def test_multiple_errors_preserve_original_values_and_expected_formats(self):
        raw = {"user_name": "张三", "employee_id": "abc", "email": "missing-at.company.com", "employee_no": "A 001"}
        parsed, errors = validate_args(EmployeeQuery, raw)
        self.assertIsNone(parsed)
        self.assertEqual({item.field for item in errors}, {"employee_id", "email", "employee_no"})
        for error in errors:
            self.assertEqual(error.received, raw[error.field])
            self.assertIn(error.field, error.message)
            self.assertIn(error.expected, error.message)
            self.assertIn(json.dumps(raw[error.field], ensure_ascii=False), error.message)
            self.assertIn("请修正后重试", error.message)
            self.assertEqual(set(error.model_dump()), {"field", "expected", "received", "message"})

    def test_employee_strings_are_strict_and_bounded(self):
        for changes in ({"user_name": ""}, {"user_name": "   "}, {"user_name": "x" * 51},
                        {"user_name": 123}, {"employee_no": "a" * 51}, {"employee_no": 123},
                        {"employee_no": "A001\n"}, {"email": "name.company.com"}, {"unknown": "extra"}):
            with self.subTest(changes=changes):
                parsed, errors = validate_args(EmployeeQuery, {"user_name": "张三", **changes})
                self.assertIsNone(parsed)
                self.assertTrue(errors)
        parsed, errors = validate_args(EmployeeQuery, {"user_name": "x" * 50, "employee_no": "A" * 50})
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed.user_name), 50)

    def test_handbook_strips_query_and_enforces_bounds(self):
        parsed, errors = validate_args(HandbookQuery, {"query": "  年假规定  "})
        self.assertEqual(errors, [])
        self.assertEqual(parsed.query, "年假规定")
        self.assertEqual(validate_args(HandbookQuery, {"query": "x" * 500})[1], [])
        for value in ("", "  ", "x" * 501, 12, None):
            with self.subTest(query=value):
                parsed, errors = validate_args(HandbookQuery, {"query": value})
                self.assertIsNone(parsed)
                self.assertEqual(errors[0].field, "query")
                self.assertIn("1–500", errors[0].expected)

    def test_date_accepts_only_documented_formats_and_valid_calendar_dates(self):
        self.assertEqual(parse_date("2024-02-29"), date(2024, 2, 29))
        self.assertEqual(parse_date("2024/02/29"), date(2024, 2, 29))
        for value in ("去年三月", "2024-2-29", "2024/02-29", "2023-02-29", "2024-13-01", "2024-01-01T00:00:00", 20240101):
            with self.subTest(value=value), self.assertRaises(ValueError) as caught:
                parse_date(value)
            self.assertIn("YYYY-MM-DD", str(caught.exception))
            self.assertIn("YYYY/MM/DD", str(caught.exception))

    def test_reusable_date_validator_produces_model_facing_field_error(self):
        class DatedQuery(BaseModel):
            model_config = ConfigDict(strict=True)
            start_date: Annotated[date, BeforeValidator(parse_date)]

        parsed, errors = validate_args(DatedQuery, {"start_date": "去年三月"})
        self.assertIsNone(parsed)
        self.assertEqual(errors[0].field, "start_date")
        self.assertEqual(errors[0].received, "去年三月")
        for expected in ("start_date", "YYYY-MM-DD", "YYYY/MM/DD", '"去年三月"', "请修正后重试"):
            self.assertIn(expected, errors[0].message)

    def test_phone_validator_enforces_documented_pattern(self):
        for value in ("123456", "+86 138-0013-8000", "01234567890123456789"):
            with self.subTest(valid=value):
                self.assertEqual(parse_phone(value), value)
        for value in ("12345", "1" * 21, "++123456", "abc12345", "123456\n", 123456):
            with self.subTest(invalid=value), self.assertRaises(ValueError):
                parse_phone(value)


class ToolValidationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        metrics.reset()
        retry_tracker.clear()
        self.addCleanup(metrics.reset)
        self.addCleanup(retry_tracker.clear)
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.resources.enter_context(patch("socket.getaddrinfo", side_effect=AssertionError("Tool tests must remain offline")))
        self.config = {"configurable": {"thread_id": "validation-thread"}}
        self.session = Mock(name="offline_session")
        self.context = AsyncMock()
        self.context.__aenter__.return_value = self.session
        self.session_factory = self.resources.enter_context(patch.object(oa_tools, "async_session_maker", return_value=self.context))
        self.employee_data = {"id": 12, "name": "张三", "employee_no": "A001", "email": "name@company.com", "department_id": 3, "status": 2}
        self.employee = SimpleNamespace(**self.employee_data, model_dump=Mock(return_value=dict(self.employee_data)))
        self.department_data = {"id": 3, "name": "研发部"}
        self.department = SimpleNamespace(**self.department_data, model_dump=Mock(return_value=dict(self.department_data)))
        self.by_name = self.resources.enter_context(patch.object(oa_tools.EmployeeRepository, "get_employee_by_name", new=AsyncMock(return_value=self.employee)))
        self.by_id = self.resources.enter_context(patch.object(oa_tools.EmployeeRepository, "get_employee", new=AsyncMock(return_value=self.employee)))
        self.by_email = self.resources.enter_context(patch.object(oa_tools.EmployeeRepository, "get_employee_by_email", new=AsyncMock(return_value=self.employee)))
        self.get_department = self.resources.enter_context(patch.object(oa_tools.DepartmentRepository, "get_department", new=AsyncMock(return_value=self.department)))
        self.retrieve = self.resources.enter_context(patch.object(oa_tools, "aretrieve_handbook", new=AsyncMock(return_value=[])))

    async def info(self, **changes):
        return await oa_tools.get_user_info.ainvoke({"user_name": "张三", **changes}, config=self.config)

    def assert_no_database(self):
        self.session_factory.assert_not_called()
        self.by_name.assert_not_awaited()
        self.by_id.assert_not_awaited()
        self.by_email.assert_not_awaited()

    async def test_valid_employee_queries_preserve_data_and_add_status(self):
        info = await self.info(employee_no="A001")
        department = await oa_tools.get_user_department.ainvoke({"user_name": "张三", "employee_no": "A001"}, config=self.config)
        self.assertEqual(info, {**self.employee_data, "employee_status": 2, "status": "ok"})
        self.assertEqual(department, {**self.department_data, "status": "ok"})
        self.assertEqual(self.by_name.await_count, 2)
        self.assertEqual(metrics.snapshot()["get_user_info"]["success"], 1)
        self.assertEqual(metrics.snapshot()["get_user_department"]["success"], 1)

    async def test_digit_string_id_and_email_select_repository_methods(self):
        self.assertEqual((await self.info(employee_id="12"))["status"], "ok")
        self.by_id.assert_awaited_once_with(self.session, 12)
        self.assertEqual((await self.info(email="name@company.com"))["status"], "ok")
        self.by_email.assert_awaited_once_with(self.session, "name@company.com")
        self.by_name.assert_not_awaited()

    async def test_locator_mismatch_is_business_miss(self):
        result = await self.info(employee_id=12, employee_no="OTHER")
        self.assertEqual(result["status"], "not_found")
        self.assertFalse(result.get("retry", False))
        self.assertEqual(metrics.snapshot()["get_user_info"]["business_miss"], 1)
        self.assertEqual(retry_tracker.get_count("validation-thread", "get_user_info"), 0)

    async def test_invalid_id_email_and_employee_number_do_not_query_database(self):
        for changes, field in (({"employee_id": "abc"}, "employee_id"), ({"email": "missing-at.company.com"}, "email"), ({"employee_no": "A 001"}, "employee_no")):
            with self.subTest(field=field):
                retry_tracker.clear()
                result = await self.info(**changes)
                self.assertEqual(result["status"], "invalid_arguments")
                self.assertIs(result["retry"], True)
                self.assertEqual(result["errors"][0]["field"], field)
                self.assertIn(field, result["error"])
                self.assertIn("请修正后重试", result["error"])
        self.assert_no_database()
        stats = metrics.snapshot()["get_user_info"]
        self.assertEqual(stats["format_error"], 3)
        self.assertEqual(stats["validation_errors"], {"employee_id": 1, "email": 1, "employee_no": 1})

    async def test_three_bad_calls_exhaust_retries_without_database_access(self):
        results = [await self.info(employee_id="abc") for _ in range(3)]
        self.assertEqual(MAX_FORMAT_RETRIES, 2)
        self.assertEqual([item["retry"] for item in results], [True, True, False])
        self.assertIn("连续 2 次", results[2]["error"])
        self.assertIn("不要继续猜测", results[2]["error"])
        self.assert_no_database()
        stats = metrics.snapshot()["get_user_info"]
        self.assertEqual({key: stats[key] for key in ("total", "format_error", "retry", "retry_exhausted")},
                         {"total": 3, "format_error": 3, "retry": 2, "retry_exhausted": 1})
        self.assertEqual(stats["validation_errors"], {"employee_id": 3})

    async def test_valid_correction_after_two_errors_executes_and_resets(self):
        await self.info(employee_id="abc")
        await self.info(employee_id="12.5")
        self.assertEqual((await self.info(employee_id="12"))["status"], "ok")
        self.by_id.assert_awaited_once_with(self.session, 12)
        self.assertEqual(retry_tracker.get_count("validation-thread", "get_user_info"), 0)
        self.assertEqual(metrics.snapshot()["get_user_info"]["retry_exhausted"], 0)

    async def test_business_misses_and_ambiguity_reset_count_without_retry(self):
        for failure in (None, MultipleResultsFound("private row detail")):
            with self.subTest(failure=type(failure).__name__):
                await self.info(employee_id="abc")
                before = metrics.snapshot()["get_user_info"]["retry"]
                self.by_name.return_value = None
                self.by_name.side_effect = failure
                result = await self.info()
                self.assertEqual(result["status"], "not_found")
                self.assertFalse(result.get("retry", False))
                self.assertEqual(retry_tracker.get_count("validation-thread", "get_user_info"), 0)
                self.assertEqual(metrics.snapshot()["get_user_info"]["retry"], before)
                self.assertNotIn("private row detail", result["error"])
        self.assertEqual(metrics.snapshot()["get_user_info"]["business_miss"], 2)

    async def test_missing_department_is_business_result(self):
        self.get_department.return_value = None
        result = await oa_tools.get_user_department.ainvoke({"user_name": "张三"}, config=self.config)
        self.assertEqual(result["status"], "not_found")
        self.assertIn("部门", result["error"])
        self.assertFalse(result.get("retry", False))
        self.assertEqual(metrics.snapshot()["get_user_department"]["retry"], 0)

    async def test_business_results_alone_never_increment_retry_metrics(self):
        for tool in (oa_tools.get_user_info, oa_tools.get_user_department):
            for ambiguity in (False, True):
                with self.subTest(tool=tool.name, ambiguity=ambiguity):
                    self.by_name.return_value = None
                    self.by_name.side_effect = MultipleResultsFound("private detail") if ambiguity else None
                    result = await tool.ainvoke({"user_name": "张三"}, config=self.config)
                    self.assertEqual(result["status"], "not_found")
                    self.assertFalse(result.get("retry", False))
                    self.assertEqual(metrics.snapshot()[tool.name]["retry"], 0)
                    self.assertEqual(retry_tracker.get_count("validation-thread", tool.name), 0)

    async def test_department_supports_id_and_email_locators(self):
        for locator in ({"employee_id": "12"}, {"email": "name@company.com"}):
            with self.subTest(locator=locator):
                result = await oa_tools.get_user_department.ainvoke({"user_name": "张三", **locator}, config=self.config)
                self.assertEqual(result, {**self.department_data, "status": "ok"})
        self.by_id.assert_awaited_once_with(self.session, 12)
        self.by_email.assert_awaited_once_with(self.session, "name@company.com")

    async def test_database_failure_is_redacted_in_response_and_single_warning(self):
        self.by_name.side_effect = RuntimeError("password=private-database-secret")
        with self.assertLogs("ai.tools.metrics", level="WARNING") as logs:
            result = await self.info()
        self.assertEqual(result["status"], "system_error")
        self.assertFalse(result.get("retry", False))
        self.assertNotIn("private-database-secret", json.dumps(result))
        self.assertEqual(len(logs.records), 1)
        self.assertIn("RuntimeError", logs.output[0])
        self.assertNotIn("private-database-secret", logs.output[0])
        self.assertEqual(metrics.snapshot()["get_user_info"]["system_error"], 1)
        self.assertEqual(metrics.snapshot()["get_user_info"]["retry"], 0)

    async def test_session_open_failure_is_also_a_safe_system_result(self):
        self.context.__aenter__.side_effect = RuntimeError("private connection URL")
        result = await self.info()
        self.assertEqual(result["status"], "system_error")
        self.assertNotIn("private connection URL", json.dumps(result))

    async def test_handbook_validation_and_retrieval_result(self):
        result = await oa_tools.search_handbook.ainvoke({"query": "   "}, config=self.config)
        self.assertIn("query", result)
        self.assertIn("请修正后重试", result)
        self.retrieve.assert_not_awaited()
        self.retrieve.return_value = [RetrievedChunk(id="test", text="年假规定", metadata={"source": "handbook.pdf"}, page=0)]
        result = await oa_tools.search_handbook.ainvoke({"query": "  年假  "}, config=self.config)
        self.retrieve.assert_awaited_once_with("年假")
        self.assertIn("年假规定", result)
        self.assertIn("第1页", result)
        self.assertEqual(retry_tracker.get_count("validation-thread", "search_handbook"), 0)

    async def test_handbook_business_miss_resets_format_retry_count(self):
        await oa_tools.search_handbook.ainvoke({"query": ""}, config=self.config)
        result = await oa_tools.search_handbook.ainvoke({"query": "年假"}, config=self.config)
        self.assertIn("未", result)
        self.assertEqual(retry_tracker.get_count("validation-thread", "search_handbook"), 0)
        stats = metrics.snapshot()["search_handbook"]
        self.assertEqual(stats["business_miss"], 1)
        self.assertEqual(stats["retry"], 1)

    async def test_handbook_system_failure_is_redacted(self):
        self.retrieve.side_effect = RuntimeError("private vector credentials")
        with self.assertLogs("ai.tools.metrics", level="WARNING") as logs:
            result = await oa_tools.search_handbook.ainvoke({"query": "年假"}, config=self.config)
        self.assertIn("暂", result)
        self.assertNotIn("private vector credentials", result)
        self.assertEqual(len(logs.records), 1)
        self.assertNotIn("private vector credentials", logs.output[0])
        self.assertEqual(metrics.snapshot()["search_handbook"]["system_error"], 1)

    async def test_handbook_exhaustion_does_not_retrieve(self):
        results = [await oa_tools.search_handbook.ainvoke({"query": ""}, config=self.config) for _ in range(3)]
        self.assertIn("请修正后重试", results[0])
        self.assertIn("请修正后重试", results[1])
        self.assertIn("不要继续猜测", results[2])
        self.retrieve.assert_not_awaited()
        stats = metrics.snapshot()["search_handbook"]
        self.assertEqual((stats["format_error"], stats["retry"], stats["retry_exhausted"]), (3, 2, 1))

    async def test_retry_keys_isolate_threads_and_tools_and_have_a_fallback(self):
        await self.info(employee_id="abc")
        result = await oa_tools.get_user_info.ainvoke({"user_name": "张三", "employee_id": "abc"}, config={"configurable": {"thread_id": "other"}})
        self.assertTrue(result["retry"])
        await oa_tools.get_user_department.ainvoke({"user_name": "张三", "employee_id": "abc"}, config=self.config)
        for thread, tool in (("validation-thread", "get_user_info"), ("other", "get_user_info"), ("validation-thread", "get_user_department")):
            self.assertEqual(retry_tracker.get_count(thread, tool), 1)
        results = [await oa_tools.get_user_info.ainvoke({"user_name": "张三", "employee_id": "abc"}) for _ in range(3)]
        self.assertEqual([item["retry"] for item in results], [True, True, False])
        self.assertEqual(retry_tracker.get_count(None, "get_user_info"), 3)

    async def test_toolnode_returns_structured_errors_instead_of_raising(self):
        node = ToolNode([oa_tools.get_user_info])
        for args in ({"user_name": "张三", "employee_id": "abc"}, {"user_name": ["张三"], "employee_id": {"bad": "type"}}, {}):
            with self.subTest(args=args):
                retry_tracker.clear()
                result = await node.ainvoke({"messages": [AIMessage(content="", tool_calls=[{
                    "id": "bad-call", "name": "get_user_info", "args": args, "type": "tool_call",
                }])]}, config=self.config)
                message = result["messages"][0]
                self.assertIsInstance(message, ToolMessage)
                payload = json.loads(message.content)
                self.assertEqual(payload["status"], "invalid_arguments")
                self.assertTrue(payload["retry"])
                self.assertIn("请修正后重试", payload["error"])
        self.assert_no_database()

    def test_injected_config_is_not_exposed_to_model(self):
        for tool in (oa_tools.get_user_info, oa_tools.get_user_department, oa_tools.search_handbook):
            with self.subTest(tool=tool.name):
                self.assertNotIn("config", tool.tool_call_schema.model_json_schema().get("properties", {}))


class MetricsAndRetryTests(unittest.TestCase):
    def setUp(self):
        metrics.reset()
        self.addCleanup(metrics.reset)

    def test_metrics_and_tracker_are_safe_under_concurrent_updates(self):
        tracker = ToolRetryTracker()

        def record(_):
            metrics.record_call("concurrent", "success")
            return tracker.record_format_error("thread", "concurrent")

        with self.assertLogs("ai.tools.metrics", level="INFO") as logs:
            with ThreadPoolExecutor(max_workers=8) as pool:
                counts = list(pool.map(record, range(100)))
        self.assertEqual(set(counts), set(range(1, 101)))
        self.assertEqual(metrics.snapshot()["concurrent"]["total"], 100)
        self.assertEqual(metrics.snapshot()["concurrent"]["success"], 100)
        self.assertEqual(len(logs.records), 100)
        tracker.reset("thread", "concurrent")
        self.assertEqual(tracker.get_count("thread", "concurrent"), 0)

    def test_failure_log_truncates_received_value_and_emits_one_warning(self):
        value = "x" * 60 + "private-tail-must-not-appear"
        with self.assertLogs("ai.tools.metrics", level="WARNING") as logs:
            metrics.record_call("get_user_info", "format_error", retries=1,
                                errors=[{"field": "email", "received": value}], retry=True)
        self.assertEqual(len(logs.records), 1)
        self.assertIn("tool_call tool=get_user_info outcome=format_error retries=1", logs.output[0])
        self.assertIn("field=email", logs.output[0])
        self.assertNotIn("private-tail-must-not-appear", logs.output[0])
        self.assertEqual(metrics.snapshot()["get_user_info"]["validation_errors"], {"email": 1})

    def test_snapshot_is_independent_and_reset_clears_counters(self):
        with self.assertLogs("ai.tools.metrics", level="WARNING"):
            metrics.record_call("get_user_info", "format_error", errors=[{"field": "email", "received": "bad"}], retry=True)
        snapshot = metrics.snapshot()
        snapshot["get_user_info"]["total"] = 999
        snapshot["get_user_info"]["validation_errors"]["email"] = 999
        self.assertEqual(metrics.snapshot()["get_user_info"]["total"], 1)
        self.assertEqual(metrics.snapshot()["get_user_info"]["validation_errors"]["email"], 1)
        metrics.reset()
        self.assertEqual(metrics.snapshot(), {})

    def test_failure_log_escapes_line_breaks_in_fields_and_values(self):
        with self.assertLogs("ai.tools.metrics", level="WARNING") as logs:
            metrics.record_call("get_user_info", "format_error", errors=[{"field": "unknown\nfield", "received": "bad\r\nvalue"}])
        message = logs.records[0].getMessage()
        self.assertNotIn("\n", message)
        self.assertNotIn("\r", message)


class EmployeeEmailRepositoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_email_lookup_is_exact_and_preserves_not_found_and_ambiguity(self):
        session = SimpleNamespace(execute=AsyncMock())
        result = session.execute.return_value
        result.scalars = Mock()
        one_or_none = result.scalars.return_value.one_or_none
        for returned in (None, SimpleNamespace(id=12)):
            one_or_none.return_value = returned
            self.assertIs(await EmployeeRepository.get_employee_by_email(session, "name@company.com"), returned)
        query = session.execute.await_args.args[0]
        self.assertIn("employee.email =", str(query))
        self.assertIn("name@company.com", query.compile().params.values())
        one_or_none.side_effect = MultipleResultsFound("duplicates")
        with self.assertRaises(MultipleResultsFound):
            await EmployeeRepository.get_employee_by_email(session, "name@company.com")


if __name__ == "__main__":
    unittest.main()

