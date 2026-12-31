from sqlmodel import Field, SQLModel

from db.models.base import DBBaseModel


class EmployeeFields(SQLModel):
    employee_no: str = Field(min_length=1, max_length=50, unique=True)
    name: str = Field(min_length=1, max_length=50, index=True)
    gender: int = Field(default=0, ge=0, le=2)
    birth_date: str | None = Field(default=None, max_length=50)
    department_id: int = Field(default=0, ge=0)
    position: str = Field(min_length=1, max_length=50)
    phone: str = Field(min_length=1, max_length=50)
    email: str = Field(min_length=1, max_length=254)
    status: int = Field(default=2, ge=0, le=3)
    entry_date: str = Field(min_length=1, max_length=50)


class Employee(DBBaseModel, EmployeeFields, table=True):
    __tablename__ = "employee"
    __table_args__ = {"sqlite_autoincrement": True}
