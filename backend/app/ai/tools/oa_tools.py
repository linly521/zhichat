import logging
from pathlib import Path

from langchain_core.tools import tool
from sqlalchemy.exc import MultipleResultsFound

from db.repository.employee_repo import EmployeeRepository
from db.repository.department_repo import DepartmentRepository
from db.database import async_session_maker
from ai.rag.chromaClient import get_vector_store

logger = logging.getLogger(__name__)


@tool
async def get_user_info(user_name: str, employee_no: str | None = None) -> dict:
    """Look up an employee by name. Supply employee_no to distinguish namesakes."""
    async with async_session_maker() as session:
        try:
            employee = await EmployeeRepository.get_employee_by_name(session, user_name, employee_no)
        except MultipleResultsFound:
            return {"error": "Multiple employees match. Ask for employee_no."}
        return employee.model_dump(mode="json") if employee else {"error": "Employee not found"}


@tool
async def get_user_department(user_name: str, employee_no: str | None = None) -> dict:
    """Look up an employee's department. Ask for employee_no if several employees share a name."""
    async with async_session_maker() as session:
        try:
            employee = await EmployeeRepository.get_employee_by_name(session, user_name, employee_no)
        except MultipleResultsFound:
            return {"error": "Multiple employees match. Ask for employee_no."}
        if not employee:
            return {"error": "Employee not found"}
        department = await DepartmentRepository.get_department(session, employee.department_id)
        return department.model_dump(mode="json") if department else {"error": "Department not found"}


@tool
async def search_handbook(query: str) -> str:
    """Search company rules and return handbook passages with source and page citations."""
    if not query.strip():
        return "No result found."
    try:
        # Client/model initialization and disk reads also run outside the event loop.
        import asyncio
        store = await asyncio.to_thread(get_vector_store)
        documents = await store.asimilarity_search(query, k=6)
    except Exception as exc:
        logger.warning("Handbook search failed (%s)", type(exc).__name__)
        return "Handbook search is unavailable. Check the embedding credentials, model and index configuration. Do not invent company rules."
    if not documents:
        return "No result found."
    passages = []
    for document in documents:
        source = Path(str(document.metadata.get("source", "EmployeeHandbook.pdf")).replace("\\", "/")).name
        page = document.metadata.get("page")
        citation = f"{source}，第{page + 1}页" if isinstance(page, int) else source
        passages.append(f"[{citation}]\n{document.page_content}")
    return "\n\n".join(passages)
