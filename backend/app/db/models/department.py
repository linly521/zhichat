from sqlmodel import Field, SQLModel

from db.models.base import DBBaseModel


class DepartmentFields(SQLModel):
    name: str = Field(min_length=1, max_length=50, unique=True)
    parent_id: int | None = Field(default=0, ge=0)
    manager_id: int | None = Field(default=0, ge=0)


class Department(DBBaseModel, DepartmentFields, table=True):
    __tablename__ = "department"
    __table_args__ = {"sqlite_autoincrement": True}
