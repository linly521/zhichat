"""Personnel reference validation, including legacy zero/unassigned values."""

from sqlalchemy.ext.asyncio import AsyncSession

from db.models.department import Department
from db.models.employee import Employee


class PersonnelIntegrityError(ValueError):
    def __init__(self, detail: str, status_code: int = 422):
        super().__init__(detail)
        self.status_code = status_code


async def validate_employee_department(session: AsyncSession, department_id: int) -> None:
    if department_id and await session.get(Department, department_id) is None:
        raise PersonnelIntegrityError("The selected department does not exist.")


async def validate_department_references(
    session: AsyncSession,
    department_id: int | None,
    parent_id: int | None,
    manager_id: int | None,
) -> None:
    if manager_id and await session.get(Employee, manager_id) is None:
        raise PersonnelIntegrityError("The selected manager does not exist.")
    visited = {department_id} if department_id is not None else set()
    while parent_id:
        if parent_id in visited:
            raise PersonnelIntegrityError("Department parents must not form a cycle.")
        visited.add(parent_id)
        parent = await session.get(Department, parent_id)
        if parent is None:
            raise PersonnelIntegrityError("The selected department parent chain contains a missing department.")
        parent_id = parent.parent_id
