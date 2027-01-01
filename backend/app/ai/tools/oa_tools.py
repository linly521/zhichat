from pathlib import Path
from typing import Any

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import MultipleResultsFound

from ai.rag.hybrid_retrieval import aretrieve_handbook
from ai.tools import metrics
from ai.tools.retry import MAX_FORMAT_RETRIES, retry_tracker
from ai.tools.validation import EmployeeQuery, HandbookQuery, validate_args
from db.database import async_session_maker
from db.repository.department_repo import DepartmentRepository
from db.repository.employee_repo import EmployeeRepository


class EmployeeToolArgs(BaseModel):
    # Keep transport validation permissive so malformed calls reach the tool body.
    model_config = ConfigDict(extra="allow")

    user_name: Any = Field(default=None, description="必填，员工姓名，去除首尾空格后 1–50 字符")
    employee_no: Any = Field(default=None, description="可选工号，1–50 个英文字母、数字、下划线或连字符（如 A001）")
    employee_id: Any = Field(default=None, description="可选员工 ID，正整数（如 12），也接受纯数字字符串")
    email: Any = Field(default=None, description="可选有效邮箱（如 name@company.com）")


class HandbookToolArgs(BaseModel):
    model_config = ConfigDict(extra="allow")

    query: Any = Field(default=None, description="必填查询文本，去除首尾空格后非空，长度 1–500 字符")


FORMAT_RETRY_EXHAUSTED = (
    f"这个工具的调用已连续 {MAX_FORMAT_RETRIES} 次参数校验未通过。"
    "请让用户直接提供准确信息（如员工工号 A001、邮箱 name@company.com），不要继续猜测参数。"
)


def _thread_id(config: RunnableConfig) -> str | None:
    return config.get("configurable", {}).get("thread_id")


def _validate_call(model, raw: dict, tool_name: str, config: RunnableConfig):
    parsed, errors = validate_args(model, raw)
    if not errors:
        return parsed, None
    attempts = retry_tracker.record_format_error(_thread_id(config), tool_name)
    exhausted = attempts > MAX_FORMAT_RETRIES
    details = [error.model_dump() for error in errors]
    metrics.record_call(
        tool_name, "format_error", retries=min(attempts, MAX_FORMAT_RETRIES),
        errors=details, retry=not exhausted, retry_exhausted=exhausted,
    )
    message = FORMAT_RETRY_EXHAUSTED if exhausted else "\n".join(error.message for error in errors)
    return None, {
        "status": "invalid_arguments", "error": message,
        "errors": details, "retry": not exhausted,
    }


async def _find_employee(session, query: EmployeeQuery):
    if query.employee_id is not None:
        employee = await EmployeeRepository.get_employee(session, query.employee_id)
    elif query.email is not None:
        employee = await EmployeeRepository.get_employee_by_email(session, str(query.email))
    else:
        employee = await EmployeeRepository.get_employee_by_name(session, query.user_name, query.employee_no)
    if employee is None:
        return None
    # Every supplied identifier must describe the same employee.
    identifiers = {
        "name": query.user_name, "employee_no": query.employee_no,
        "id": query.employee_id, "email": query.email,
    }
    if any(value is not None and getattr(employee, field) != value for field, value in identifiers.items()):
        return None
    return employee


async def _employee_call(tool_name: str, raw: dict, config: RunnableConfig, *, department: bool = False) -> dict:
    query, invalid = _validate_call(EmployeeQuery, raw, tool_name, config)
    if invalid is not None:
        return invalid
    thread_id = _thread_id(config)
    retries = min(retry_tracker.get_count(thread_id, tool_name), MAX_FORMAT_RETRIES)
    try:
        async with async_session_maker() as session:
            employee = await _find_employee(session, query)
            if employee is None:
                result = {"status": "not_found", "error": "未找到符合所提供姓名及标识的员工，请核对信息。"}
            elif department:
                record = await DepartmentRepository.get_department(session, employee.department_id)
                result = (
                    {**record.model_dump(mode="json"), "status": "ok"}
                    if record else {"status": "not_found", "error": "该员工的部门不存在，请联系管理员核对部门信息。"}
                )
            else:
                data = employee.model_dump(mode="json")
                # Preserve the personnel status while reserving status for the call outcome.
                result = {**data, "employee_status": data["status"], "status": "ok"}
    except MultipleResultsFound:
        result = {
            "status": "not_found",
            "error": "有多名员工符合查询条件，请提供准确工号 employee_no、员工 ID employee_id 或邮箱 email 以消除歧义。",
        }
    except Exception as exc:
        metrics.record_call(tool_name, "system_error", retries=retries, exception_type=type(exc).__name__)
        return {"status": "system_error", "error": "员工信息查询暂时不可用，请稍后再试或联系管理员。"}
    retry_tracker.reset(thread_id, tool_name)
    metrics.record_call(tool_name, "success" if result["status"] == "ok" else "business_miss", retries=retries)
    return result


@tool(args_schema=EmployeeToolArgs)
async def get_user_info(
    user_name: Any = None, employee_no: Any = None, employee_id: Any = None, email: Any = None,
    *, config: RunnableConfig, **extra: Any,
) -> dict:
    """按姓名查询员工。姓名去除首尾空格后 1–50 字符；可提供工号（1–50 个英文字母、数字、_、-）、正整数员工 ID（如 12）或邮箱（如 name@company.com）区分同名员工。所有提供的标识须匹配同一员工。返回 status 为调用状态，employee_status 为员工的人事状态。参数错误时按返回提示修正重试；retry=false 时停止猜测并询问用户。"""
    return await _employee_call("get_user_info", {
        "user_name": user_name, "employee_no": employee_no,
        "employee_id": employee_id, "email": email, **extra,
    }, config)


@tool(args_schema=EmployeeToolArgs)
async def get_user_department(
    user_name: Any = None, employee_no: Any = None, employee_id: Any = None, email: Any = None,
    *, config: RunnableConfig, **extra: Any,
) -> dict:
    """按姓名查询员工部门。姓名去除首尾空格后 1–50 字符；可提供工号（1–50 个英文字母、数字、_、-）、正整数员工 ID（如 12）或邮箱（如 name@company.com）区分同名员工。所有提供的标识须匹配同一员工。参数错误时按返回提示修正重试；retry=false 时停止猜测并询问用户。"""
    return await _employee_call("get_user_department", {
        "user_name": user_name, "employee_no": employee_no,
        "employee_id": employee_id, "email": email, **extra,
    }, config, department=True)


@tool(args_schema=HandbookToolArgs)
async def search_handbook(query: Any = None, *, config: RunnableConfig, **extra: Any) -> str:
    """搜索公司制度并返回带来源和页码的手册片段。query 必须为文本，去除首尾空格后非空且为 1–500 字符。参数错误时按提示修正重试；提示不要继续猜测时应询问用户。"""
    tool_name = "search_handbook"
    parsed, invalid = _validate_call(HandbookQuery, {"query": query, **extra}, tool_name, config)
    if invalid is not None:
        return invalid["error"]
    thread_id = _thread_id(config)
    retries = min(retry_tracker.get_count(thread_id, tool_name), MAX_FORMAT_RETRIES)
    try:
        documents = await aretrieve_handbook(parsed.query)
        passages = []
        for document in documents:
            source = Path(str(document.metadata.get("source", "EmployeeHandbook.pdf")).replace("\\", "/")).name
            page = document.page
            citation = f"{source}，第{page + 1}页" if isinstance(page, int) and not isinstance(page, bool) and page >= 0 else source
            passages.append(f"[{citation}]\n{document.text}")
    except Exception as exc:
        metrics.record_call(tool_name, "system_error", retries=retries, exception_type=type(exc).__name__)
        return "员工手册检索暂时不可用，请稍后再试或联系管理员。请勿编造公司制度。"
    retry_tracker.reset(thread_id, tool_name)
    metrics.record_call(tool_name, "success" if passages else "business_miss", retries=retries)
    return "\n\n".join(passages) if passages else "未找到相关手册内容，请补充具体的问题或关键词。"
