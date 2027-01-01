from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from db.database import begin_personnel_write, save_record
from db.models.department import Department
from db.models.employee import Employee
from db.repository.integrity import PersonnelIntegrityError, validate_employee_department


class EmployeeRepository:
    @staticmethod
    async def create_employee(session: AsyncSession, employee: Employee) -> Employee:
        await begin_personnel_write(session)
        await validate_employee_department(session, employee.department_id)
        return await save_record(session, employee)

    @staticmethod
    async def get_employee(session: AsyncSession, employee_id: int) -> Employee | None:
        return await session.get(Employee, employee_id)

    @staticmethod
    async def get_employee_by_name(
        session: AsyncSession, name: str, employee_no: str | None = None
    ) -> Employee | None:
        query = select(Employee).where(Employee.name == name)
        if employee_no:
            query = query.where(Employee.employee_no == employee_no)
        # Report ambiguity instead of silently returning a different namesake.
        return (await session.execute(query.limit(2))).scalars().one_or_none()

    @staticmethod
    async def get_employee_by_email(session: AsyncSession, email: str) -> Employee | None:
        query = select(Employee).where(Employee.email == email)
        return (await session.execute(query.limit(2))).scalars().one_or_none()

    @staticmethod
    async def get_all_employees(session: AsyncSession) -> list[Employee]:
        result = await session.execute(select(Employee).order_by(Employee.id))
        return list(result.scalars())

    @classmethod
    async def update_employee(
        cls, session: AsyncSession, employee_id: int, employee_data: dict
    ) -> Employee | None:
        await begin_personnel_write(session)
        employee = await cls.get_employee(session, employee_id)
        if employee is None:
            return None
        await validate_employee_department(
            session, employee_data.get("department_id", employee.department_id)
        )
        employee.sqlmodel_update(employee_data)
        employee.edit_time = datetime.now()
        return await save_record(session, employee)

    @classmethod
    async def delete_employee(cls, session: AsyncSession, employee_id: int) -> bool:
        await begin_personnel_write(session)
        employee = await cls.get_employee(session, employee_id)
        if employee is None:
            return False
        managed = await session.scalar(
            select(Department.id).where(Department.manager_id == employee_id).limit(1)
        )
        if managed is not None:
            raise PersonnelIntegrityError("Reassign this employee's department manager roles before deleting them.", 409)
        await session.delete(employee)
        await session.commit()
        return True
