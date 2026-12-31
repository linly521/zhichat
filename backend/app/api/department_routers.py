from fastapi import APIRouter, HTTPException, status

from api.schema.personnel import DepartmentCreate, DepartmentUpdate
from db.database import SessionDep
from db.models.department import Department
from db.repository.department_repo import DepartmentRepository

department_router = APIRouter(prefix="/department", tags=["department"])


def require_department(department: Department | None) -> Department:
    if department is None:
        raise HTTPException(status_code=404, detail="Department not found")
    return department


@department_router.post("/add", response_model=Department, status_code=status.HTTP_201_CREATED)
async def create_department(department: DepartmentCreate, session: SessionDep):
    record = Department.model_validate(department)
    return await DepartmentRepository.create_department(session, record)


@department_router.get("/get_by_name/{department_name}", response_model=Department)
async def get_department_by_name(department_name: str, session: SessionDep):
    return require_department(
        await DepartmentRepository.get_department_by_name(session, department_name)
    )


@department_router.get("/{department_id}", response_model=Department)
async def get_department(department_id: int, session: SessionDep):
    return require_department(await DepartmentRepository.get_department(session, department_id))


@department_router.get("/", response_model=list[Department])
async def get_all_departments(session: SessionDep):
    return await DepartmentRepository.get_all_departments(session)


@department_router.put("/update/{department_id}", response_model=Department)
async def update_department(
    department_id: int, department_data: DepartmentUpdate, session: SessionDep
):
    changes = department_data.model_dump(exclude_unset=True)
    return require_department(
        await DepartmentRepository.update_department(session, department_id, changes)
    )


@department_router.delete("/del/{department_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_department(department_id: int, session: SessionDep):
    if not await DepartmentRepository.delete_department(session, department_id):
        raise HTTPException(status_code=404, detail="Department not found")
