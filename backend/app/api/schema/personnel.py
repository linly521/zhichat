"""Write schemas. The service owns timestamps and never updates primary keys."""

from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

from db.models.department import DepartmentFields
from db.models.employee import EmployeeFields


class DepartmentCreate(DepartmentFields):
    model_config = ConfigDict(str_strip_whitespace=True)
    id: int | None = Field(default=None, gt=0)


class EmployeeCreate(EmployeeFields):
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


class EmployeeUpdate(UpdateFields):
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
