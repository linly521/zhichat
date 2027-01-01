"""Write schemas. The service owns timestamps and never updates primary keys."""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ai.tools.validation import normalize_date_string, parse_phone, validate_email_string
from db.models.department import DepartmentFields
from db.models.employee import EmployeeFields


DATE_MESSAGE = "日期格式需为 YYYY-MM-DD 或 YYYY/MM/DD（如 2025-03-01，且须为真实存在的日期）"
PHONE_MESSAGE = "电话号码需以 + 或数字开头，其后为数字、短横线或空格，共 6–20 位（如 +86 138-0013-8000）"
EMAIL_MESSAGE = "邮箱格式不正确（如 name@company.com）"


class EmployeeFieldRules(BaseModel):
    """Field checks shared by create and update; column types stay unchanged."""

    @model_validator(mode="before")
    @classmethod
    def normalize_employee_fields(cls, data):
        if not isinstance(data, dict):
            return data
        unknown = None
        for field in ("birth_date", "entry_date"):
            value = data.get(field, unknown)
            if isinstance(value, str) and value != "":
                try:
                    data = {**data, field: normalize_date_string(value)}
                except Exception:
                    raise ValueError(f"{field}: {DATE_MESSAGE}") from None
        phone = data.get("phone", unknown)
        if isinstance(phone, str) and phone != "":
            try:
                parse_phone(phone)
            except Exception:
                raise ValueError(f"phone: {PHONE_MESSAGE}") from None
        email = data.get("email", unknown)
        if isinstance(email, str) and email != "":
            try:
                data = {**data, "email": validate_email_string(email)}
            except Exception:
                raise ValueError(f"email: {EMAIL_MESSAGE}") from None
        return data


class DepartmentCreate(DepartmentFields):
    model_config = ConfigDict(str_strip_whitespace=True)
    id: int | None = Field(default=None, gt=0)


class EmployeeCreate(EmployeeFieldRules, EmployeeFields):
    model_config = ConfigDict(str_strip_whitespace=True)
    id: int | None = Field(default=None, gt=0)


class UpdateFields(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    nullable: ClassVar[set[str]] = set()

    @model_validator(mode="after")
    def validate_changes(self):
        if not self.model_fields_set:
            raise ValueError("Provide at least one editable field")
        for field in self.model_fields_set - self.nullable:
            if getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class DepartmentUpdate(UpdateFields):
    nullable = {"parent_id", "manager_id"}
    name: str | None = Field(default=None, min_length=1, max_length=50)
    parent_id: int | None = Field(default=None, ge=0)
    manager_id: int | None = Field(default=None, ge=0)


class EmployeeUpdate(EmployeeFieldRules, UpdateFields):
    nullable = {"birth_date"}
    employee_no: str | None = Field(default=None, min_length=1, max_length=50)
    name: str | None = Field(default=None, min_length=1, max_length=50)
    gender: int | None = Field(default=None, ge=0, le=2)
    birth_date: str | None = Field(default=None, max_length=50)
    department_id: int | None = Field(default=None, ge=0)
    position: str | None = Field(default=None, min_length=1, max_length=50)
    phone: str | None = Field(default=None, min_length=1, max_length=50)
    email: str | None = Field(default=None, min_length=1, max_length=254)
    status: int | None = Field(default=None, ge=0, le=3)
    entry_date: str | None = Field(default=None, min_length=1, max_length=50)
