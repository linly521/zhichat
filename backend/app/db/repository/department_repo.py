from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from db.database import begin_personnel_write, save_record
from db.models.department import Department
from db.models.employee import Employee
from db.repository.integrity import PersonnelIntegrityError, validate_department_references


class DepartmentRepository:
    @staticmethod
    async def create_department(session: AsyncSession, department: Department) -> Department:
        await begin_personnel_write(session)
        await validate_department_references(
            session, department.id, department.parent_id, department.manager_id
        )
        return await save_record(session, department)

    @staticmethod
    async def get_department(session: AsyncSession, department_id: int) -> Department | None:
        return await session.get(Department, department_id)

    @staticmethod
    async def get_department_by_name(session: AsyncSession, name: str) -> Department | None:
        result = await session.execute(select(Department).where(Department.name == name))
        return result.scalars().one_or_none()

    @staticmethod
    async def get_all_departments(session: AsyncSession) -> list[Department]:
        result = await session.execute(select(Department).order_by(Department.id))
        return list(result.scalars())

    @classmethod
    async def update_department(
        cls, session: AsyncSession, department_id: int, department_data: dict
    ) -> Department | None:
        await begin_personnel_write(session)
        department = await cls.get_department(session, department_id)
        if department is None:
            return None
        await validate_department_references(
            session,
            department_id,
            department_data.get("parent_id", department.parent_id),
            department_data.get("manager_id", department.manager_id),
        )
        department.sqlmodel_update(department_data)
        department.edit_time = datetime.now()
        return await save_record(session, department)

    @classmethod
    async def delete_department(cls, session: AsyncSession, department_id: int) -> bool:
        await begin_personnel_write(session)
        department = await cls.get_department(session, department_id)
        if department is None:
            return False
        employee = await session.scalar(
            select(Employee.id).where(Employee.department_id == department_id).limit(1)
        )
        child = await session.scalar(
            select(Department.id).where(Department.parent_id == department_id).limit(1)
        )
        if employee is not None or child is not None:
            raise PersonnelIntegrityError("Move this department's employees and child departments before deleting it.", 409)
        await session.delete(department)
        await session.commit()
        return True
