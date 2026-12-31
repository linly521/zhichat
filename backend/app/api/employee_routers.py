from fastapi import APIRouter, HTTPException, status
from sqlalchemy.exc import MultipleResultsFound

from api.schema.personnel import EmployeeCreate, EmployeeUpdate
from db.database import SessionDep
from db.models.employee import Employee
from db.repository.employee_repo import EmployeeRepository

employee_router = APIRouter(prefix="/employee", tags=["employee"])


def require_employee(employee: Employee | None) -> Employee:
    if employee is None:
        raise HTTPException(status_code=404, detail="Employee not found")
    return employee


@employee_router.post("/add", status_code=status.HTTP_201_CREATED)
async def add_employee(employee: EmployeeCreate, session: SessionDep):
    record = await EmployeeRepository.create_employee(session, Employee.model_validate(employee))
    return {"message": "Employee added successfully", "id": record.id}


@employee_router.get("/get/{employee_id}", response_model=Employee)
async def get_employee(employee_id: int, session: SessionDep):
    return require_employee(await EmployeeRepository.get_employee(session, employee_id))


@employee_router.get("/get_all", response_model=list[Employee])
async def get_all_employees(session: SessionDep):
    return await EmployeeRepository.get_all_employees(session)


@employee_router.put("/update/{employee_id}", response_model=Employee)
async def update_employee(employee_id: int, employee_data: EmployeeUpdate, session: SessionDep):
    changes = employee_data.model_dump(exclude_unset=True)
    return require_employee(
        await EmployeeRepository.update_employee(session, employee_id, changes)
    )


@employee_router.delete("/delete/{employee_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_employee(employee_id: int, session: SessionDep):
    if not await EmployeeRepository.delete_employee(session, employee_id):
        raise HTTPException(status_code=404, detail="Employee not found")


@employee_router.get("/get_by_name/{name}", response_model=Employee)
async def get_employee_by_name(name: str, session: SessionDep, employee_no: str | None = None):
    try:
        employee = await EmployeeRepository.get_employee_by_name(session, name, employee_no)
    except MultipleResultsFound as exc:
        raise HTTPException(status_code=409, detail="Multiple employees match. Provide employee_no.") from exc
    return require_employee(employee)
