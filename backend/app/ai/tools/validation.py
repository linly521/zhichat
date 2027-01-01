"""Strict, reusable validation performed inside tool functions."""

import json
import re
from datetime import date
from typing import Annotated, Any, TypeVar

from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, StringConstraints, ValidationError
from pydantic_core import PydanticCustomError


DATE_EXPECTED = "YYYY-MM-DD 或 YYYY/MM/DD（如 2025-03-01）"
PHONE_EXPECTED = "电话号码，可带开头 +，其后为数字、短横线或空格，共 6–20 位（如 +86 138-0013-8000）"
ID_EXPECTED = "正整数（如 12）"


def parse_date(value: Any) -> date:
    """Parse only the two documented date formats, including calendar validity."""
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}(-[0-9]{2}-|/[0-9]{2}/)[0-9]{2}", value):
        raise PydanticCustomError("date_format", "期望{expected}", {"expected": DATE_EXPECTED})
    try:
        return date.fromisoformat(value.replace("/", "-"))
    except ValueError:
        raise PydanticCustomError("date_format", "期望{expected}", {"expected": DATE_EXPECTED}) from None


def parse_phone(value: Any) -> str:
    """Validate a phone number without silently changing its formatting."""
    if not isinstance(value, str) or not re.fullmatch(r"\+?[0-9][0-9\- ]{5,19}", value):
        raise PydanticCustomError("phone_format", "期望{expected}", {"expected": PHONE_EXPECTED})
    return value


def parse_id(value: Any) -> int:
    """Accept positive integers and ASCII digit strings, rejecting bools and floats."""
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        try:
            value = int(value)
        except ValueError:
            raise PydanticCustomError("id_format", "期望{expected}", {"expected": ID_EXPECTED}) from None
    if type(value) is not int or value <= 0:
        raise PydanticCustomError("id_format", "期望{expected}", {"expected": ID_EXPECTED})
    return value


ValidDate = Annotated[date, BeforeValidator(parse_date)]
PhoneNumber = Annotated[str, BeforeValidator(parse_phone)]
PositiveID = Annotated[int, Field(gt=0), BeforeValidator(parse_id)]


def normalize_date_string(value: str) -> str:
    """Validate a stored date string and return its canonical ISO form."""
    return parse_date(value).isoformat()


def validate_email_string(value: str) -> str:
    """Validate an email for the write API while keeping the column a plain string."""
    try:
        # Syntax-only check; special-use domains (.invalid) stay allowed for synthetic data.
        return validate_email(value, check_deliverability=False, test_environment=True).normalized
    except EmailNotValidError:
        raise PydanticCustomError(
            "email_format", "期望{expected}", {"expected": "有效邮箱地址（如 name@company.com）"}
        ) from None


class EmployeeQuery(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    user_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    employee_no: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,50}$")] | None = None
    employee_id: PositiveID | None = None
    email: EmailStr | None = None


class HandbookQuery(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class FieldError(BaseModel):
    field: str
    expected: str
    received: Any
    message: str


_EXPECTED_FIELDS = {
    "user_name": "非空姓名字符串，去除首尾空白后长度为 1–50 个字符",
    "employee_no": "1–50 位字母、数字、下划线或短横线（^[A-Za-z0-9_-]{1,50}$）",
    "employee_id": ID_EXPECTED,
    "email": "有效邮箱地址（如 name@company.com）",
    "query": "非空查询字符串，去除首尾空白后长度为 1–500 个字符",
}
_EXPECTED_TYPES = {
    "string_type": "字符串",
    "int_type": "整数",
    "float_type": "数字",
    "bool_type": "布尔值",
    "date_type": DATE_EXPECTED,
    "model_type": "参数对象",
    "extra_forbidden": "仅使用工具声明的参数字段",
}


def _received_value(raw: Any, location: tuple, fallback: Any) -> Any:
    current = raw
    for part in location:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, (list, tuple)) and isinstance(part, int) and 0 <= part < len(current):
            current = current[part]
        else:
            return fallback
    return current


ModelT = TypeVar("ModelT", bound=BaseModel)


def validate_args(model: type[ModelT], raw: dict) -> tuple[ModelT | None, list[FieldError]]:
    """Return structured errors so invalid tool arguments remain visible to the model."""
    try:
        return model.model_validate(raw), []
    except ValidationError as exc:
        errors = []
        for error in exc.errors(include_url=False):
            location = error["loc"]
            field = ".".join(str(part) for part in location) or "__root__"
            expected = (
                error.get("ctx", {}).get("expected")
                or _EXPECTED_FIELDS.get(str(location[0]) if location else "")
                or _EXPECTED_TYPES.get(error["type"], "符合字段约束的值")
            )
            received = _received_value(raw, location, error.get("input"))
            displayed = json.dumps(received, ensure_ascii=False, default=lambda value: str(value))
            message = f"参数 {field} 格式错误：期望{expected}，你传入的是 {displayed}。请修正后重试。"
            errors.append(FieldError(field=field, expected=expected, received=received, message=message))
        return None, errors
