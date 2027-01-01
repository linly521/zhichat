"""Offline API regressions using disposable data and deterministic chat models.

Run from backend/: python -m unittest tests.test_regressions -v
No company database, vector collection, model server, or provider key is used.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack, closing
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID, uuid4


BACKEND = Path(__file__).resolve().parents[1]
SCRATCH = tempfile.TemporaryDirectory(prefix="zhichat-regressions-")
SCRATCH_PATH = Path(SCRATCH.name)
DATABASE = SCRATCH_PATH / "personnel.sqlite3"
CHECKPOINTS = SCRATCH_PATH / "checkpoints.sqlite3"
ENVIRONMENT = patch.dict(
    os.environ,
    {
        "DATABASE_URL": f"sqlite+aiosqlite:///{DATABASE.as_posix()}",
        "CHECKPOINT_PATH": str(CHECKPOINTS),
        "CHROMA_PATH": str(SCRATCH_PATH / "unused-vectors"),
        "DEFAULT_MODEL": "qwen-plus",
        "EMBEDDING_MODEL": "text-embedding-v3",
        "EMBEDDING_PROVIDER": "dashscope",
        "DASHSCOPE_API_KEY": "offline-test-key",
        "OPENAI_API_KEY": "offline-test-key",
        "DEEPSEEK_API_KEY": "offline-test-key",
        "RERANK_ENABLED": "false",
        "DEV": "false",
        "DEBUG": "false",
        "LANGCHAIN_TRACING": "false",
        "LANGCHAIN_TRACING_V2": "false",
        "LANGSMITH_TRACING": "false",
        "ANONYMIZED_TELEMETRY": "false",
    },
)
ENVIRONMENT.start()
sys.path.insert(0, str(BACKEND / "app"))

from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult  # noqa: E402

import main  # noqa: E402
from ai.agent.agents import AgentRegistry  # noqa: E402
from api.chat_routes import message_generator, thread_key  # noqa: E402
from api.schema.chatSchema import StreamInput  # noqa: E402
from core.config import settings  # noqa: E402


def tearDownModule():
    ENVIRONMENT.stop()
    SCRATCH.cleanup()


class CountingModel(BaseChatModel):
    """Counts the real graph's HumanMessages, including restored checkpoints."""

    @property
    def _llm_type(self):
        return "offline-counting-model"

    def bind_tools(self, tools, **kwargs):
        return self

    @staticmethod
    def answer(messages):
        humans = [item for item in messages if isinstance(item, HumanMessage)]
        if humans[-1].content == "fail-model":
            raise RuntimeError("private provider detail must not reach the client")
        return f"turns={len(humans)}"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return ChatResult(
            generations=[ChatGeneration(message=AIMessage(content=self.answer(messages)))]
        )

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        answer = self.answer(messages)
        for part in (answer[:3], answer[3:]):
            yield ChatGenerationChunk(message=AIMessageChunk(content=part))


def frames(response):
    return [
        json.loads(line[len("data: "):])
        for line in response.text.splitlines()
        if line.startswith("data: ")
    ]


class APIRegressions(unittest.TestCase):
    def setUp(self):
        # Refuse to reset anything if production modules were imported first.
        self.assertEqual(settings.CHECKPOINT_PATH, CHECKPOINTS)
        self.assertIn(DATABASE.as_posix(), settings.DATABASE_URL)
        for candidate in SCRATCH_PATH.glob("*.sqlite3*"):
            candidate.unlink()
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        # Any unexpected provider request fails before DNS resolution.
        self.resources.enter_context(
            patch("socket.getaddrinfo", side_effect=AssertionError("Network access is forbidden in regressions"))
        )
        self.resources.enter_context(patch("ai.agent.oa_assistant.get_model", return_value=CountingModel()))
        self.resources.enter_context(patch("ai.agent.multi_agent.get_model", return_value=CountingModel()))
        self.resources.enter_context(patch("ai.agent.simple_assistant.get_model", return_value=CountingModel()))
        self.client = None
        self.addCleanup(self.close_client)
        self.open_client()

    def open_client(self):
        self.client = TestClient(main.app)
        self.client.__enter__()

    def close_client(self):
        if self.client is not None:
            self.client.__exit__(None, None, None)
            self.client = None

    def restart(self):
        self.close_client()
        self.open_client()

    def department(self, name="Quality", **changes):
        response = self.client.post("/department/add", json={"name": name, **changes})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def employee(self, employee_no="SYN001", name="Synthetic Person", **changes):
        data = {
            "employee_no": employee_no,
            "name": name,
            "position": "Tester",
            "phone": "000-0000",
            "email": f"{employee_no.lower()}@example.test",
            "entry_date": "2024-01-01",
            **changes,
        }
        response = self.client.post("/employee/add", json=data)
        self.assertEqual(response.status_code, 201, response.text)
        record = self.client.get(f"/employee/get/{response.json()['id']}")
        self.assertEqual(record.status_code, 200, record.text)
        return record.json()

    def invoke(self, thread="conversation", agent="oa-assistant", message="hello"):
        response = self.client.post(
            "/chat/invoke",
            json={"message": message, "thread_id": thread, "agent_id": agent},
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_health_and_catalog_do_not_construct_models_or_vectors(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})
        self.assertEqual(
            {item["key"] for item in self.client.get("/chat/agents").json()},
            {"general-assistant", "math-assistant", "code-assistant", "oa-assistant", "multi-agent-supervisor"},
        )
        self.assertEqual(main.app.state.agents.graphs, {})
        self.assertFalse((SCRATCH_PATH / "unused-vectors").exists())

    def test_all_five_assistants_are_real_graphs_with_separate_history(self):
        for agent in ("general-assistant", "math-assistant", "code-assistant", "oa-assistant", "multi-agent-supervisor"):
            with self.subTest(agent=agent):
                self.assertEqual(self.invoke(agent=agent)["content"], "turns=1")
                self.assertEqual(self.invoke(agent=agent)["content"], "turns=2")
                regenerated = self.client.post("/chat/invoke", json={
                    "message": "retry", "thread_id": "conversation", "agent_id": agent, "regenerate": True,
                })
                self.assertEqual(regenerated.status_code, 200, regenerated.text)
                self.assertEqual(regenerated.json()["content"], "turns=2")
                self.assertEqual(self.invoke(agent=agent)["content"], "turns=3")

    def test_regenerate_invoke_and_stream_replace_reply_without_duplicate_human(self):
        self.invoke(message="first")
        self.invoke(message="last human")
        for endpoint in ("invoke", "stream"):
            with self.subTest(endpoint=endpoint):
                response = self.client.post(f"/chat/{endpoint}", json={
                    "message": "this must not become a new human turn", "thread_id": "conversation",
                    "agent_id": "oa-assistant", "regenerate": True,
                })
                self.assertEqual(response.status_code, 200, response.text)
                answer = response.json() if endpoint == "invoke" else next(
                    frame["content"] for frame in frames(response) if frame["type"] == "message"
                )
                self.assertEqual(answer["content"], "turns=2")
                graph = main.app.state.agents.get("oa-assistant")
                state = self.client.portal.call(graph.aget_state, {
                    "configurable": {"thread_id": "oa-assistant:conversation"},
                })
                self.assertEqual([item.content for item in state.values["messages"] if isinstance(item, HumanMessage)], [
                    "first", "last human",
                ])
                self.assertEqual(len(state.values["messages"]), 4)
                self.assertFalse(state.next)

    def test_regenerate_without_completed_history_returns_409(self):
        for endpoint in ("invoke", "stream"):
            response = self.client.post(f"/chat/{endpoint}", json={
                "message": "retry", "thread_id": "missing", "regenerate": True,
            })
            self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(main.app.state.agents.active, {})

    def test_department_crud_defaults_lookup_and_partial_updates(self):
        before = datetime.now()
        record = self.department(name="  Quality  ")
        identifier = record["id"]
        self.assertIsInstance(identifier, int)
        self.assertEqual(record["name"], "Quality")
        self.assertEqual(record["parent_id"], 0)
        self.assertTrue(before <= datetime.fromisoformat(record["create_time"]) <= datetime.now())
        self.assertIsNotNone(record["edit_time"])
        self.assertEqual(self.client.get(f"/department/{identifier}").json(), record)
        self.assertEqual(self.client.get("/department/get_by_name/Quality").json()["id"], identifier)
        self.assertEqual([item["id"] for item in self.client.get("/department/").json()], [identifier])

        result = self.client.put(
            f"/department/update/{identifier}", json={"name": "Review", "manager_id": None}
        )
        self.assertEqual(result.status_code, 200, result.text)
        updated = result.json()
        self.assertEqual(updated["name"], "Review")
        self.assertEqual(updated["parent_id"], record["parent_id"])
        self.assertIsNone(updated["manager_id"])
        self.assertEqual(updated["create_time"], record["create_time"])
        self.assertGreaterEqual(updated["edit_time"], record["edit_time"])
        self.assertEqual(self.client.delete(f"/department/del/{identifier}").status_code, 204)
        self.assertEqual(self.client.get(f"/department/{identifier}").status_code, 404)
        self.assertEqual(self.client.get("/department/").json(), [])

    def test_employee_crud_defaults_lookup_and_partial_updates(self):
        department = self.department()
        record = self.employee(department_id=department["id"], birth_date="1990-01-01")
        identifier = record["id"]
        self.assertEqual(record["gender"], 0)
        self.assertEqual(record["status"], 2)
        self.assertIsNotNone(record["create_time"])
        self.assertEqual(self.client.get("/employee/get_by_name/Synthetic%20Person").json()["id"], identifier)
        self.assertEqual([item["id"] for item in self.client.get("/employee/get_all").json()], [identifier])
        result = self.client.put(
            f"/employee/update/{identifier}", json={"phone": "111-1111", "birth_date": None, "status": 0}
        )
        self.assertEqual(result.status_code, 200, result.text)
        updated = result.json()
        self.assertEqual(updated["phone"], "111-1111")
        self.assertEqual(updated["employee_no"], record["employee_no"])
        self.assertEqual(updated["department_id"], department["id"])
        self.assertEqual(updated["status"], 0)
        self.assertIsNone(updated["birth_date"])
        self.assertEqual(updated["create_time"], record["create_time"])
        self.assertGreaterEqual(updated["edit_time"], record["edit_time"])
        self.assertEqual(self.client.delete(f"/employee/delete/{identifier}").status_code, 204)
        self.assertEqual(self.client.get(f"/employee/get/{identifier}").status_code, 404)
        self.assertEqual(self.client.get("/employee/get_all").json(), [])

    def test_audit_fields_and_primary_keys_cannot_be_overwritten_by_updates(self):
        untrusted_time = "2000-01-01T00:00:00"
        for kind, record, update_url, get_url in (
            ("department", self.department(create_time=untrusted_time, edit_time=untrusted_time),
             "/department/update/", "/department/"),
            ("employee", self.employee(create_time=untrusted_time, edit_time=untrusted_time),
             "/employee/update/", "/employee/get/"),
        ):
            with self.subTest(kind=kind):
                self.assertNotEqual(record["create_time"], untrusted_time)
                response = self.client.put(
                    update_url + str(record["id"]),
                    json={"id": 99999, "create_time": untrusted_time, "edit_time": untrusted_time, "name": "Renamed"},
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["id"], record["id"])
                self.assertEqual(response.json()["create_time"], record["create_time"])
                self.assertNotEqual(response.json()["edit_time"], untrusted_time)
                self.assertEqual(self.client.get(get_url + "99999").status_code, 404)

    def test_duplicate_identifiers_are_conflicts_and_transaction_recovers(self):
        department = self.department()
        self.assertEqual(self.client.post("/department/add", json={"name": department["name"]}).status_code, 409)
        self.department("After duplicate")
        employee = self.employee()
        self.assertEqual(
            self.client.post("/employee/add", json={key: employee[key] for key in (
                "employee_no", "name", "position", "phone", "email", "entry_date"
            )}).status_code,
            409,
        )
        other = self.employee(employee_no="SYN002", name="Different Person")
        self.assertEqual(self.client.put(f"/employee/update/{other['id']}", json={"employee_no": employee["employee_no"]}).status_code, 409)
        self.assertEqual(self.client.get(f"/employee/get/{other['id']}").json()["employee_no"], "SYN002")
        self.assertEqual(self.client.put(f"/department/update/{department['id']}", json={"name": "After duplicate"}).status_code, 409)
        self.assertEqual(self.client.get(f"/department/{department['id']}").json()["name"], "Quality")

    def test_namesakes_require_employee_number_instead_of_silently_picking_one(self):
        first = self.employee(employee_no="SYN001")
        second = self.employee(employee_no="SYN002")
        url = "/employee/get_by_name/Synthetic%20Person"
        self.assertEqual(self.client.get(url).status_code, 409)
        for record in (first, second):
            with self.subTest(employee_no=record["employee_no"]):
                self.assertEqual(self.client.get(url, params={"employee_no": record["employee_no"]}).json()["id"], record["id"])
        self.assertEqual(self.client.get(url, params={"employee_no": "missing"}).status_code, 404)

    def test_missing_records_consistently_return_404(self):
        requests = (
            ("get", "/employee/get/123", None),
            ("get", "/employee/get_by_name/Missing", None),
            ("put", "/employee/update/123", {"name": "Missing"}),
            ("delete", "/employee/delete/123", None),
            ("get", "/department/123", None),
            ("get", "/department/get_by_name/Missing", None),
            ("put", "/department/update/123", {"name": "Missing"}),
            ("delete", "/department/del/123", None),
        )
        for method, url, body in requests:
            with self.subTest(method=method, url=url):
                self.assertEqual(self.client.request(method, url, json=body).status_code, 404)

    def test_invalid_writes_return_validation_errors_without_mutation(self):
        department = self.department()
        employee = self.employee()
        requests = (
            ("post", "/department/add", {}),
            ("post", "/department/add", {"name": "  "}),
            ("post", "/employee/add", {"name": "Incomplete"}),
            ("put", f"/department/update/{department['id']}", {}),
            ("put", f"/department/update/{department['id']}", {"name": None}),
            ("put", f"/department/update/{department['id']}", {"parent_id": -1}),
            ("put", f"/employee/update/{employee['id']}", {"id": 99}),
            ("put", f"/employee/update/{employee['id']}", {"gender": 3}),
            ("put", f"/employee/update/{employee['id']}", {"status": None}),
            ("put", f"/employee/update/{employee['id']}", {"name": "  "}),
        )
        for method, url, body in requests:
            with self.subTest(method=method, url=url, body=body):
                self.assertEqual(self.client.request(method, url, json=body).status_code, 422)
        self.assertEqual(self.client.get(f"/department/{department['id']}").json(), department)
        self.assertEqual(self.client.get(f"/employee/get/{employee['id']}").json(), employee)

    def test_employee_write_fields_are_format_checked_and_dates_normalized(self):
        employee = self.employee()
        bad_writes = (
            ("put", {"birth_date": "2024-13-01"}),
            ("put", {"birth_date": "下周一"}),
            ("put", {"phone": "123"}),
            ("put", {"phone": "abc-defg"}),
            ("put", {"email": "zhang@"}),
            ("put", {"email": "no-at-sign"}),
        )
        for method, body in bad_writes:
            with self.subTest(body=body):
                response = self.client.request(method, f"/employee/update/{employee['id']}", json=body)
                self.assertEqual(response.status_code, 422, response.text)
                self.assertIn(next(iter(body)), response.text)
        unchanged = self.client.get(f"/employee/get/{employee['id']}").json()
        self.assertEqual(unchanged, employee)

        add_bad_email = self.client.post("/employee/add", json={
            "employee_no": "SYN900", "name": "Bad Email", "position": "Tester",
            "phone": "000-0000", "email": "bad@@example", "entry_date": "2024-01-01",
        })
        self.assertEqual(add_bad_email.status_code, 422, add_bad_email.text)

        normalized = self.client.put(f"/employee/update/{employee['id']}", json={"birth_date": "1990/01/01"})
        self.assertEqual(normalized.status_code, 200, normalized.text)
        self.assertEqual(normalized.json()["birth_date"], "1990-01-01")
        self.assertEqual(self.client.put(f"/employee/update/{employee['id']}", json={"birth_date": None}).status_code, 200)

    def test_chat_rejects_invalid_payloads_and_reserved_configuration(self):
        invalid = (
            {}, {"message": ""}, {"message": "  "}, {"message": "hi", "thread_id": "unsafe:namespace"},
            {"message": "hi", "agent_id": "missing"},
            *({"message": "hi", "agent_config": {key: "injected"}} for key in (
                "thread_id", "model", "checkpoint_id", "checkpoint_ns", "checkpoint_map", "__private"
            )),
        )
        for endpoint in ("invoke", "stream"):
            for body in invalid:
                with self.subTest(endpoint=endpoint, body=body):
                    self.assertEqual(self.client.post(f"/chat/{endpoint}", json=body).status_code, 422)

    def test_personnel_references_must_exist_and_failed_updates_are_atomic(self):
        department = self.department()
        employee = self.employee(department_id=department["id"])
        for field in ("parent_id", "manager_id"):
            with self.subTest(field=field):
                created = self.client.post("/department/add", json={"name": "Invalid", field: 999999})
                self.assertEqual(created.status_code, 422, created.text)
                updated = self.client.put(
                    f"/department/update/{department['id']}",
                    json={"name": "Must not persist", field: 999999},
                )
                self.assertEqual(updated.status_code, 422, updated.text)
        self.assertEqual(self.client.get(f"/department/{department['id']}").json(), department)
        data = {key: employee[key] for key in (
            "employee_no", "name", "position", "phone", "email", "entry_date"
        )}
        data.update(employee_no="INVALID", department_id=999999)
        self.assertEqual(self.client.post("/employee/add", json=data).status_code, 422)
        updated = self.client.put(
            f"/employee/update/{employee['id']}",
            json={"name": "Must not persist", "department_id": 999999},
        )
        self.assertEqual(updated.status_code, 422, updated.text)
        self.assertEqual(self.client.get(f"/employee/get/{employee['id']}").json(), employee)
        self.assertEqual(len(self.client.get("/employee/get_all").json()), 1)

    def test_department_parents_reject_direct_and_indirect_cycles(self):
        parent = self.department("Root")
        child = self.department("Child", parent_id=parent["id"])
        leaf = self.department("Leaf", parent_id=child["id"])
        for identifier in (parent["id"], child["id"], leaf["id"]):
            response = self.client.put(
                f"/department/update/{parent['id']}", json={"parent_id": identifier}
            )
            self.assertEqual(response.status_code, 422, response.text)
        response = self.client.post(
            "/department/add", json={"id": 500, "name": "Self parent", "parent_id": 500}
        )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.get(f"/department/{parent['id']}").json()["parent_id"], 0)
        # Zero and null remain supported for legacy unassigned references.
        response = self.client.put(
            f"/department/update/{leaf['id']}", json={"parent_id": None, "manager_id": 0}
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_damaged_legacy_parent_chains_are_rejected_without_looping(self):
        first = self.department("First")
        second = self.department("Second")
        with closing(sqlite3.connect(DATABASE)) as connection:
            connection.execute("UPDATE department SET parent_id = ? WHERE id = ?", (second["id"], first["id"]))
            connection.execute("UPDATE department SET parent_id = ? WHERE id = ?", (first["id"], second["id"]))
            connection.commit()
        response = self.client.post("/department/add", json={"name": "Cycle descendant", "parent_id": first["id"]})
        self.assertEqual(response.status_code, 422, response.text)
        with closing(sqlite3.connect(DATABASE)) as connection:
            connection.execute("UPDATE department SET parent_id = 999999 WHERE id = ?", (second["id"],))
            connection.commit()
        response = self.client.post("/department/add", json={"name": "Orphan descendant", "parent_id": first["id"]})
        self.assertEqual(response.status_code, 422, response.text)

    def test_deletion_requires_reassigning_personnel_references(self):
        parent = self.department("Root")
        child = self.department("Child", parent_id=parent["id"])
        employee = self.employee(department_id=parent["id"])
        response = self.client.put(f"/department/update/{child['id']}", json={"manager_id": employee["id"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.client.delete(f"/department/del/{parent['id']}").status_code, 409)
        self.assertEqual(self.client.delete(f"/employee/delete/{employee['id']}").status_code, 409)
        self.assertEqual(self.client.put(f"/employee/update/{employee['id']}", json={"department_id": 0}).status_code, 200)
        self.assertEqual(self.client.delete(f"/department/del/{parent['id']}").status_code, 409)
        self.assertEqual(self.client.put(f"/department/update/{child['id']}", json={"parent_id": 0, "manager_id": None}).status_code, 200)
        self.assertEqual(self.client.delete(f"/department/del/{parent['id']}").status_code, 204)
        self.assertEqual(self.client.delete(f"/employee/delete/{employee['id']}").status_code, 204)

    def test_deleted_personnel_ids_are_not_reused_in_new_databases(self):
        first_department = self.department("First")
        first_employee = self.employee()
        self.assertEqual(self.client.delete(f"/department/del/{first_department['id']}").status_code, 204)
        self.assertEqual(self.client.delete(f"/employee/delete/{first_employee['id']}").status_code, 204)
        self.assertGreater(self.department("Second")["id"], first_department["id"])
        self.assertGreater(self.employee("SYN002")["id"], first_employee["id"])

    def test_concurrent_assignment_and_deletion_cannot_create_orphans(self):
        for attempt in range(4):
            department = self.department(f"Concurrent {attempt}")
            barrier = Barrier(2)

            def assign_employee():
                barrier.wait(timeout=5)
                return self.client.post("/employee/add", json={
                    "employee_no": f"RACE{attempt}", "name": "Concurrent employee",
                    "position": "Tester", "phone": "000-0000",
                    "email": "race@example.test", "entry_date": "2024-01-01",
                    "department_id": department["id"],
                })

            def delete_department():
                barrier.wait(timeout=5)
                return self.client.delete(f"/department/del/{department['id']}")

            with ThreadPoolExecutor(max_workers=2) as executor:
                assigned = executor.submit(assign_employee)
                deleted = executor.submit(delete_department)
                outcomes = (assigned.result(timeout=10).status_code, deleted.result(timeout=10).status_code)
            self.assertIn(outcomes, {(201, 409), (422, 204)})
        departments = {item["id"] for item in self.client.get("/department/").json()}
        for employee in self.client.get("/employee/get_all").json():
            self.assertIn(employee["department_id"], departments)

    def test_invoke_generates_thread_and_run_ids_and_retains_context(self):
        first = self.invoke(thread=None)
        UUID(first["thread_id"])
        UUID(first["run_id"])
        self.assertEqual(first["type"], "ai")
        self.assertEqual(first["content"], "turns=1")
        second = self.invoke(thread=first["thread_id"])
        self.assertEqual(second["content"], "turns=2")
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertEqual(second["thread_id"], first["thread_id"])

    def test_stream_has_metadata_final_message_end_and_shared_invoke_history(self):
        response = self.client.post("/chat/stream", json={"message": "first", "stream_tokens": False})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.headers["content-type"].startswith("text/event-stream"))
        self.assertEqual(response.headers["cache-control"], "no-cache")
        events = frames(response)
        self.assertEqual(events[0]["type"], "metadata")
        self.assertEqual(events[-1]["type"], "end")
        self.assertNotIn("token", [item["type"] for item in events])
        metadata = events[0]["content"]
        UUID(metadata["thread_id"])
        UUID(metadata["run_id"])
        message = [item["content"] for item in events if item["type"] == "message"][-1]
        self.assertEqual(message["content"], "turns=1")
        self.assertEqual(message["thread_id"], metadata["thread_id"])
        self.assertEqual(message["run_id"], metadata["run_id"])
        self.assertEqual(self.invoke(thread=metadata["thread_id"])["content"], "turns=2")
        followup = self.client.post("/chat/stream", json={"message": "third", "thread_id": metadata["thread_id"]})
        self.assertEqual(followup.status_code, 200, followup.text)
        self.assertEqual([item["content"]["content"] for item in frames(followup) if item["type"] == "message"][-1], "turns=3")

    def test_sqlite_checkpoints_survive_restart_and_isolate_agents_and_threads(self):
        self.assertEqual(self.invoke(thread="shared")["content"], "turns=1")
        self.assertEqual(self.invoke(thread="shared")["content"], "turns=2")
        self.assertEqual(self.invoke(thread="other")["content"], "turns=1")
        self.assertEqual(self.invoke(thread="shared", agent="multi-agent-supervisor")["content"], "turns=1")
        self.restart()
        self.assertEqual(self.invoke(thread="shared")["content"], "turns=3")
        self.assertEqual(self.invoke(thread="shared", agent="multi-agent-supervisor")["content"], "turns=2")
        self.assertEqual(self.invoke(thread="other")["content"], "turns=2")
        with closing(sqlite3.connect(CHECKPOINTS)) as connection:
            keys = {row[0] for row in connection.execute("SELECT DISTINCT thread_id FROM checkpoints")}
        self.assertIn("oa-assistant:shared", keys)
        self.assertIn("multi-agent-supervisor:shared", keys)
        self.assertIn("oa-assistant:other", keys)

    def test_deletion_clears_persistent_history_for_both_assistants(self):
        for agent in ("oa-assistant", "multi-agent-supervisor"):
            self.assertEqual(self.invoke(thread="erase", agent=agent)["content"], "turns=1")
            self.assertEqual(self.invoke(thread="erase", agent=agent)["content"], "turns=2")
        self.assertEqual(self.client.delete("/chat/threads/erase", params={"agent_id": "oa-assistant"}).status_code, 204)
        self.restart()
        self.assertEqual(self.invoke(thread="erase")["content"], "turns=1")
        self.assertEqual(self.invoke(thread="erase", agent="multi-agent-supervisor")["content"], "turns=3")
        self.assertEqual(self.client.delete("/chat/threads/erase", params={"agent_id": "multi-agent-supervisor"}).status_code, 204)
        self.restart()
        self.assertEqual(self.invoke(thread="erase", agent="multi-agent-supervisor")["content"], "turns=1")
        self.assertEqual(self.invoke(thread="erase")["content"], "turns=2")

    def test_busy_conversation_rejects_overlap_and_delete_then_releases(self):
        registry = main.app.state.agents
        with registry.reserve(thread_key("oa-assistant", "busy")):
            for endpoint in ("invoke", "stream"):
                with self.subTest(endpoint=endpoint):
                    response = self.client.post(f"/chat/{endpoint}", json={"message": "hello", "thread_id": "busy"})
                    self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(self.client.delete("/chat/threads/busy").status_code, 409)
            self.assertEqual(self.invoke(thread="different")["content"], "turns=1")
            self.assertEqual(self.invoke(thread="busy", agent="multi-agent-supervisor")["content"], "turns=1")
        self.assertEqual(self.invoke(thread="busy")["content"], "turns=1")

    def test_provider_errors_are_safe_and_release_the_conversation(self):
        response = self.client.post("/chat/invoke", json={"message": "fail-model", "thread_id": "invoke-error"})
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("private provider detail", response.text)
        self.assertEqual(self.invoke(thread="invoke-error")["content"], "turns=2")

        response = self.client.post("/chat/stream", json={"message": "fail-model", "thread_id": "stream-error"})
        self.assertEqual(response.status_code, 200, response.text)
        events = frames(response)
        self.assertEqual([item["type"] for item in events], ["metadata", "error", "end"])
        self.assertNotIn("private provider detail", response.text)
        self.assertEqual(self.invoke(thread="stream-error")["content"], "turns=2")

    def test_personnel_tools_serialize_models_and_disambiguate_namesakes(self):
        from ai.tools import oa_tools

        department = self.department()
        first = self.employee(employee_no="SYN001", department_id=department["id"])
        call = self.client.portal.call
        args = {"user_name": first["name"]}
        info = call(oa_tools.get_user_info.ainvoke, args)
        self.assertEqual(info["status"], "ok")
        self.assertEqual(info["employee_status"], first["status"])
        self.assertEqual({key: info[key] for key in first if key != "status"}, {key: value for key, value in first.items() if key != "status"})
        self.assertEqual(call(oa_tools.get_user_department.ainvoke, args), {**department, "status": "ok"})
        self.employee(employee_no="SYN002", department_id=0)
        for tool in (oa_tools.get_user_info, oa_tools.get_user_department):
            with self.subTest(tool=tool.name):
                ambiguous = call(tool.ainvoke, args)
                self.assertIn("employee_no", ambiguous["error"])
                self.assertEqual(call(tool.ainvoke, {"user_name": "Missing"})["status"], "not_found")
        selected = {**args, "employee_no": "SYN001"}
        self.assertEqual(call(oa_tools.get_user_info.ainvoke, selected)["id"], first["id"])
        self.assertEqual(call(oa_tools.get_user_department.ainvoke, selected)["id"], department["id"])
        missing_department = call(oa_tools.get_user_department.ainvoke, {**args, "employee_no": "SYN002"})
        self.assertEqual(missing_department["status"], "not_found")
        self.assertIn("部门不存在", missing_department["error"])


class StreamingLifecycleRegressions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.registry = AgentRegistry(checkpointer=None)
        self.user = StreamInput(message="hello", thread_id="lifecycle")
        self.key = thread_key(self.user.agent_id, self.user.thread_id)
        self.kwargs = {"input": {}, "config": {"run_id": uuid4()}}

    async def collect(self, graph, **user_changes):
        user = self.user.model_copy(update=user_changes)
        token = self.registry.acquire(self.key)
        return [json.loads(item[len("data: "):]) async for item in message_generator(
            user, graph, self.kwargs, self.registry, token
        )]

    async def test_tokens_filter_tool_blocks_humans_and_hidden_experts(self):
        class Graph:
            async def astream(self, **kwargs):
                yield "messages", (AIMessageChunk(content="hidden"), {"tags": ["skip_stream"]})
                yield "messages", (AIMessageChunk(content=[
                    {"type": "text", "text": "visible"},
                    {"type": "tool_use", "name": "private", "input": {}},
                ]), {})
                yield "updates", {"model": {"messages": [HumanMessage(content="hello"), AIMessage(content="final")]}}
                yield "updates", {"math_agent": {"messages": [AIMessage(content="expert internal")]}}

        events = await self.collect(Graph())
        self.assertEqual([item["type"] for item in events], ["metadata", "token", "message", "end"])
        self.assertEqual(events[1]["content"], "visible")
        self.assertEqual(events[2]["content"]["content"], "final")
        self.assertNotIn(self.key, self.registry.active)

    async def test_generator_close_releases_only_its_own_reservation(self):
        class Graph:
            async def astream(self, **kwargs):
                yield "messages", (AIMessageChunk(content="unused"), {})

        token = self.registry.acquire(self.key)
        generator = message_generator(self.user, Graph(), self.kwargs, self.registry, token)
        self.assertIn('"metadata"', await anext(generator))
        await generator.aclose()
        self.assertNotIn(self.key, self.registry.active)
        replacement = self.registry.acquire(self.key)
        # Delayed response cleanup must not unlock a new run.
        self.registry.release(self.key, token)
        self.assertIs(self.registry.active[self.key], replacement)
        self.registry.release(self.key, replacement)

    async def test_cancellation_releases_the_conversation_without_error_events(self):
        started = asyncio.Event()

        class Graph:
            async def astream(self, **kwargs):
                started.set()
                await asyncio.Event().wait()
                yield  # Make this an async generator.

        token = self.registry.acquire(self.key)
        generator = message_generator(self.user, Graph(), self.kwargs, self.registry, token)
        await anext(generator)  # Initial metadata is emitted before the graph starts.
        pending = asyncio.create_task(anext(generator))
        await asyncio.wait_for(started.wait(), timeout=2)
        pending.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await pending
        self.assertNotIn(self.key, self.registry.active)

    async def response_for_failed_send(self):
        from starlette.requests import Request
        from api.chat_routes import stream

        graph = Mock()
        graph.aget_state = AsyncMock(return_value=SimpleNamespace(tasks=[]))
        graph.astream = Mock(side_effect=AssertionError("Graph must not start before response headers are sent"))
        self.registry.graphs[self.user.agent_id] = graph
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
            "app": SimpleNamespace(state=SimpleNamespace(agents=self.registry)),
        }
        response = await stream(self.user, Request(scope))
        self.assertIn(self.key, self.registry.active)
        return response, scope, graph

    async def test_response_header_send_failure_releases_reservation_before_generator_starts(self):
        from starlette.requests import ClientDisconnect

        response, scope, graph = await self.response_for_failed_send()
        receive = AsyncMock(side_effect=AssertionError("ASGI 2.4 failure must not await receive"))
        sent = []

        async def send(message):
            sent.append(message["type"])
            raise OSError("Synthetic peer disconnect before headers")

        with self.assertRaises(ClientDisconnect):
            await response(scope, receive, send)
        self.assertEqual(sent, ["http.response.start"])
        receive.assert_not_awaited()
        graph.astream.assert_not_called()
        self.assertNotIn(self.key, self.registry.active)

    async def test_failed_old_response_does_not_release_a_replacement_reservation(self):
        from starlette.requests import ClientDisconnect

        response, scope, graph = await self.response_for_failed_send()
        original = self.registry.active[self.key]
        replacement = None

        async def send(message):
            nonlocal replacement
            self.assertEqual(message["type"], "http.response.start")
            self.registry.release(self.key, original)
            replacement = self.registry.acquire(self.key)
            raise OSError("Synthetic disconnect after a replacement run acquires the conversation")

        try:
            with self.assertRaises(ClientDisconnect):
                await response(scope, AsyncMock(), send)
            graph.astream.assert_not_called()
            self.assertIsNotNone(replacement)
            self.assertIs(self.registry.active.get(self.key), replacement)
        finally:
            if replacement is not None:
                self.registry.release(self.key, replacement)

    async def test_body_send_failure_closes_started_generator_and_allows_retry(self):
        from starlette.requests import ClientDisconnect, Request
        from api.chat_routes import stream

        closed = asyncio.Event()

        async def body(*args):
            try:
                yield "data: first\n\n"
                yield "data: second\n\n"
            finally:
                closed.set()

        graph = Mock()
        graph.aget_state = AsyncMock(return_value=SimpleNamespace(tasks=[]))
        self.registry.graphs[self.user.agent_id] = graph
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.4"},
            "app": SimpleNamespace(state=SimpleNamespace(agents=self.registry)),
        }
        receive = AsyncMock(side_effect=AssertionError("ASGI 2.4 must not await receive"))
        sent = []

        async def failed_send(message):
            sent.append(message)
            if message["type"] == "http.response.body":
                raise OSError("Synthetic peer disconnect during response body")

        with patch("api.chat_routes.message_generator", side_effect=body):
            response = await stream(self.user, Request(scope))
            with self.assertRaises(ClientDisconnect):
                await response(scope, receive, failed_send)
            self.assertEqual([item["type"] for item in sent], ["http.response.start", "http.response.body"])
            self.assertEqual(sent[-1]["body"], b"data: first\n\n")
            self.assertTrue(closed.is_set(), "The suspended body generator must close before the response returns")
            self.assertNotIn(self.key, self.registry.active)

            # A new request on the same conversation can start and complete immediately.
            retry = await stream(self.user, Request(scope))
            retry_send = AsyncMock()
            await retry(scope, receive, retry_send)
            self.assertEqual(retry_send.await_args_list[-1].args[0], {
                "type": "http.response.body", "body": b"", "more_body": False,
            })
            self.assertNotIn(self.key, self.registry.active)
        receive.assert_not_awaited()


class HandbookRegressions(unittest.TestCase):
    def test_real_temporary_chroma_preserves_legacy_metadata_and_imports_idempotently(self):
        import chromadb
        from chromadb.config import Settings as ChromaSettings
        from langchain_core.documents import Document
        from langchain_core.embeddings import Embeddings
        from ai.rag import chromaClient as rag
        from ai.tools import oa_tools

        class SyntheticEmbeddings(Embeddings):
            def embed_documents(self, texts):
                return [[1.0] * 1024 for _ in texts]

            def embed_query(self, text):
                return [1.0] * 1024

        clients = []
        original_client = chromadb.PersistentClient

        def persistent_client(*args, **kwargs):
            client = original_client(*args, **kwargs)
            clients.append(client)
            return client

        with tempfile.TemporaryDirectory(prefix="zhichat-chroma-") as temporary:
            path = Path(temporary) / "synthetic-index"
            rag.get_vector_store.cache_clear()
            try:
                with patch.object(settings, "CHROMA_PATH", path), patch.object(
                    rag, "get_embeddings", return_value=SyntheticEmbeddings()
                ), patch.object(rag.chromadb, "PersistentClient", side_effect=persistent_client), patch(
                    "socket.getaddrinfo", side_effect=AssertionError("This Chroma regression must stay offline")
                ):
                    legacy_client = persistent_client(path=str(path), settings=ChromaSettings(anonymized_telemetry=False))
                    legacy = legacy_client.create_collection("handbook")
                    legacy.add(
                        ids=["legacy-random-id"], documents=["Same   passage"],
                        metadatas=[{"source": r"C:\old\Handbook.pdf", "page": 0}],
                        embeddings=[[1.0] * 1024],
                    )
                    self.assertIsNone(legacy.metadata)
                    _, reopened = rag.get_collection()
                    self.assertIsNone(reopened.metadata)
                    self.assertIsNone(legacy_client.get_collection("handbook").metadata)
                    documents = [
                        Document(page_content="Same passage", metadata={"source": "/new/HANDBOOK.pdf", "page": 0}),
                        Document(page_content="New synthetic policy", metadata={"source": "/new/Handbook.pdf", "page": 4}),
                    ]
                    self.assertEqual(rag.import_documents(documents + documents), {"added": 1, "total": 2})
                    self.assertEqual(rag.import_documents(documents), {"added": 0, "total": 2})
                    self.assertIn("legacy-random-id", legacy.get()["ids"])
                    self.assertIsNone(legacy_client.get_collection("handbook").metadata)
                    # Hybrid retrieval reads the same persistent index; reranking is disabled for tests.
                    citation = asyncio.run(oa_tools.search_handbook.ainvoke({"query": "synthetic policy"}))
                    self.assertIn("[Handbook.pdf，第5页]", citation)
                    self.assertIn("New synthetic policy", citation)

                    legacy.modify(metadata={rag.PROVIDER_KEY: "ollama", rag.MODEL_KEY: "bge-m3"})
                    with self.assertRaisesRegex(ValueError, "different embedding model"):
                        rag.get_collection()
                    self.assertEqual(legacy_client.get_collection("handbook").metadata[rag.MODEL_KEY], "bge-m3")
            finally:
                rag.get_vector_store.cache_clear()
                # Chroma 1.5 has close(); older supported releases expose stop().
                if clients and hasattr(clients[0], "close"):
                    for client in reversed(clients):
                        client.close()
                elif clients:
                    from chromadb.api.shared_system_client import SharedSystemClient
                    clients[0]._system.stop()
                    SharedSystemClient.clear_system_cache()

    def test_search_uses_hybrid_retrieval_cites_pages_and_handles_empty_or_unavailable_index(self):
        from ai.rag.hybrid_retrieval import RetrievedChunk
        from ai.tools import oa_tools

        retrieve = AsyncMock(return_value=[])
        with patch.object(oa_tools, "aretrieve_handbook", retrieve) as hybrid:
            self.assertIn("未找到", asyncio.run(oa_tools.search_handbook.ainvoke({"query": "leave"})))
            retrieve.assert_awaited_once_with("leave")
            retrieve.return_value = [RetrievedChunk(
                id="synthetic-chunk", text="Synthetic policy passage",
                metadata={"source": r"C:\synthetic\EmployeeHandbook.pdf", "page": 4}, page=4,
            )]
            result = asyncio.run(oa_tools.search_handbook.ainvoke({"query": "leave"}))
            self.assertIn("[EmployeeHandbook.pdf，第5页]", result)
            self.assertIn("Synthetic policy passage", result)
            self.assertNotIn(r"C:\synthetic", result)
            retrieve.side_effect = RuntimeError("private embedding provider detail")
            result = asyncio.run(oa_tools.search_handbook.ainvoke({"query": "leave"}))
            self.assertIn("暂时不可用", result)
            self.assertNotIn("private embedding provider detail", result)
            before = hybrid.call_count
            self.assertIn("请修正后重试", asyncio.run(oa_tools.search_handbook.ainvoke({"query": "  "})))
            self.assertEqual(hybrid.call_count, before)

    def test_import_deduplicates_legacy_ids_repeated_files_and_input_chunks(self):
        from ai.rag import chromaClient as rag
        from langchain_core.documents import Document

        existing = [Document(page_content="Same   passage", metadata={"source": r"C:\old\Handbook.pdf", "page": 0})]

        class Collection:
            def count(self):
                return len(existing)

            def get(self, offset=0, limit=500, include=None):
                subset = existing[offset:offset + limit]
                return {"documents": [item.page_content for item in subset], "metadatas": [item.metadata for item in subset]}

        class Store:
            def add_documents(self, documents, ids):
                self_ids.extend(ids)
                existing.extend(documents)

        self_ids = []
        collection = Collection()
        same = Document(page_content="Same passage", metadata={"source": "/new/HANDBOOK.pdf", "page": 0})
        new = Document(page_content="Same passage", metadata={"source": "/new/HANDBOOK.pdf", "page": 1})
        with patch.object(rag, "get_embeddings", return_value=object()), patch.object(
            rag, "get_collection", return_value=(None, collection)
        ), patch.object(rag, "get_vector_store", return_value=Store()):
            self.assertEqual(rag.import_documents([same, new, new]), {"added": 1, "total": 2})
            self.assertEqual(rag.import_documents([same, new]), {"added": 0, "total": 2})
        self.assertEqual(len(self_ids), 1)
        self.assertEqual(self_ids[0], rag.document_key(new))

    def test_collection_rejects_embedding_model_provider_and_dimension_mismatches(self):
        from ai.rag import chromaClient as rag

        collection = Mock()
        collection.count.return_value = 1
        collection.get.return_value = {"embeddings": [[0.0] * 1024]}
        collection.metadata = {rag.PROVIDER_KEY: "dashscope", rag.MODEL_KEY: "text-embedding-v3"}
        rag.check_collection(collection)
        for metadata in (
            {rag.PROVIDER_KEY: "ollama"},
            {rag.MODEL_KEY: "different-model"},
        ):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                collection.metadata = metadata
                rag.check_collection(collection)
        collection.metadata = {}
        collection.get.return_value = {"embeddings": [[0.0, 0.0]]}
        with self.assertRaises(ValueError):
            rag.check_collection(collection)


class PromptRecordingModel(CountingModel):
    """Counting model that also keeps the system prompt of every call."""

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        system = next((item for item in messages if isinstance(item, SystemMessage)), None)
        SYSTEM_PROMPTS.append(str(system.content) if system is not None else "")
        return super()._generate(messages, stop=stop, run_manager=run_manager, **kwargs)

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


SYSTEM_PROMPTS: list[str] = []


MODEL_INPUTS: list[list] = []


class FixedReplyModel(BaseChatModel):
    """Offline stand-in for the summariser and the fact extractor."""

    reply: str = ""

    @property
    def _llm_type(self):
        return "offline-fixed-reply"

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        MODEL_INPUTS.append(list(messages))
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.reply))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._generate(messages, stop=stop, run_manager=run_manager, **kwargs)


class LayeredMemoryRegressions(unittest.TestCase):
    """Working window, conversation summary, long-term memory and write gating."""

    SUMMARY = "用户目标：了解假期制度\n已确认事实：年假条款在第一页\n未决问题：剩余可休天数"

    def setUp(self):
        self.assertEqual(settings.CHECKPOINT_PATH, CHECKPOINTS)
        for candidate in SCRATCH_PATH.glob("*.sqlite3*"):
            candidate.unlink()
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.resources.enter_context(
            patch("socket.getaddrinfo", side_effect=AssertionError("Network access is forbidden in regressions"))
        )
        SYSTEM_PROMPTS.clear()
        MODEL_INPUTS.clear()
        self.resources.enter_context(patch("ai.agent.oa_assistant.get_model", return_value=PromptRecordingModel()))
        self.summary_model = FixedReplyModel(reply=self.SUMMARY)
        self.resources.enter_context(patch("ai.memory.summarizer.get_model", return_value=self.summary_model))
        self.fact_model = FixedReplyModel(reply='{"facts": []}')
        self.resources.enter_context(patch("ai.memory.extraction.get_model", return_value=self.fact_model))
        self.client = None
        self.addCleanup(self.close_client)
        self.open_client()

    def open_client(self):
        self.client = TestClient(main.app)
        self.client.__enter__()

    def close_client(self):
        if self.client is not None:
            self.client.__exit__(None, None, None)
            self.client = None

    def ask(self, message, thread="memory"):
        response = self.client.post("/chat/invoke", json={
            "message": message, "thread_id": thread, "agent_id": "oa-assistant",
        })
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["content"]

    def state(self, thread="memory"):
        graph = main.app.state.agents.get("oa-assistant")
        return self.client.portal.call(graph.aget_state, {
            "configurable": {"thread_id": f"oa-assistant:{thread}"},
        })

    def humans(self, thread="memory"):
        return [item.content for item in self.state(thread).values["messages"] if isinstance(item, HumanMessage)]

    def memories(self, status="all"):
        return self.client.get("/memory", params={"status": status}).json()

    def summary_of(self, thread="memory"):
        return self.client.get("/memory/summary", params={"thread_id": thread, "agent_id": "oa-assistant"})

    def test_working_window_is_trimmed_and_summary_replaces_old_turns(self):
        self.resources.enter_context(patch.object(settings, "MEMORY_WINDOW_TURNS", 2))
        self.resources.enter_context(patch.object(settings, "MEMORY_CONTEXT_CHAR_BUDGET", 1_000_000))
        for turn in range(1, 6):
            self.assertEqual(self.ask(f"第{turn}轮问题"), f"turns={min(turn, 2)}" if turn > 2 else f"turns={turn}")

        self.assertEqual(self.humans(), ["第4轮问题", "第5轮问题"])
        self.assertEqual(len(self.state().values["messages"]), 4)
        summary = self.summary_of()
        self.assertEqual(summary.status_code, 200, summary.text)
        self.assertGreaterEqual(summary.json()["covered_messages"], 2)
        self.assertIn("年假条款", summary.json()["summary"])
        self.assertIn("年假条款", SYSTEM_PROMPTS[-1])
        self.assertTrue(self.state().values["memory_block"].endswith(self.SUMMARY) or
                        self.SUMMARY in self.state().values["memory_block"])

    def test_thirty_turn_conversation_keeps_early_content_in_the_summary(self):
        self.resources.enter_context(patch.object(settings, "MEMORY_WINDOW_TURNS", 2))
        for turn in range(1, 31):
            self.ask(f"第{turn}轮：我的年假还剩几天？")
        self.assertEqual(len(self.humans()), 2)
        self.assertEqual(len(self.state().values["messages"]), 4)
        summary = self.summary_of().json()
        self.assertGreaterEqual(summary["covered_messages"], 50)
        summarised = "\n".join(str(item.content) for call in MODEL_INPUTS for item in call)
        self.assertIn("第1轮", summarised)
        self.assertIn("年假条款", SYSTEM_PROMPTS[-1])

    def test_explicit_fact_is_recalled_in_a_new_thread(self):
        self.fact_model.reply = (
            '{"facts": [{"kind": "name", "key": "名字", "content": "张三",'
            ' "quote": "我叫张三"}]}'
        )
        self.ask("记住我叫张三，以后叫我名字就行", thread="first")
        stored = self.memories()
        self.assertEqual([item["content"] for item in stored], ["张三"])
        self.assertEqual(stored[0]["source_thread_id"], "first")

        self.ask("我叫什么？", thread="second")
        self.assertIn("张三", SYSTEM_PROMPTS[-1])
        self.assertIn("长期记忆", SYSTEM_PROMPTS[-1])

    def test_conflicting_fact_supersedes_the_old_one_and_newest_wins(self):
        self.fact_model.reply = (
            '{"facts": [{"kind": "preference", "key": "偏好:语言", "content": "英语",'
            ' "quote": "我偏好英语"}]}'
        )
        self.ask("记住我偏好英语", thread="first")
        self.fact_model.reply = (
            '{"facts": [{"kind": "preference", "key": "偏好:语言", "content": "中文",'
            ' "quote": "我偏好中文"}]}'
        )
        self.ask("记住我偏好中文", thread="second")

        history = self.memories()
        self.assertEqual(len(history), 2)
        active = [item for item in history if item["status"] == "active"]
        superseded = [item for item in history if item["status"] == "superseded"]
        self.assertEqual([item["content"] for item in active], ["中文"])
        self.assertEqual(superseded[0]["superseded_by"], active[0]["id"])

        self.ask("我偏好什么语言？", thread="third")
        self.assertIn("中文", SYSTEM_PROMPTS[-1])
        self.assertNotIn("；英语", SYSTEM_PROMPTS[-1])

    def test_temporary_information_is_never_stored(self):
        self.fact_model.reply = (
            '{"facts": [{"kind": "fact", "key": "临时", "content": "下午请假",'
            ' "quote": "我今天下午请假"}]}'
        )
        self.ask("我今天下午请假", thread="first")
        self.assertEqual(self.memories(), [])

    def test_inferred_content_is_dropped_and_only_the_user_quote_is_kept(self):
        self.fact_model.reply = (
            '{"facts": [{"kind": "fact", "key": "偏好:饮料", "content": "用户喜欢咖啡",'
            ' "quote": "用户喜欢咖啡"}]}'
        )
        self.ask("记住我的工号是 A001", thread="first")
        stored = self.memories()
        self.assertEqual(len(stored), 1)
        self.assertEqual(stored[0]["kind"], "note")
        self.assertEqual(stored[0]["content"], "记住我的工号是 A001")
        self.assertEqual(stored[0]["quote"], stored[0]["content"])

    def test_disabled_memory_skips_compression_and_writes(self):
        self.resources.enter_context(patch.object(settings, "MEMORY_ENABLED", False))
        self.resources.enter_context(patch.object(settings, "MEMORY_WINDOW_TURNS", 1))
        self.fact_model.reply = (
            '{"facts": [{"kind": "name", "key": "名字", "content": "张三", "quote": "我叫张三"}]}'
        )
        for turn in range(1, 4):
            self.ask(f"第{turn}轮")
        self.ask("记住我叫张三")
        self.assertEqual(len(self.humans()), 4)
        self.assertEqual(self.memories(), [])
        self.assertEqual(self.summary_of().status_code, 404)
        self.assertNotIn("长期记忆", SYSTEM_PROMPTS[-1])

    def test_summary_failure_keeps_the_conversation_and_history(self):
        self.resources.enter_context(patch.object(settings, "MEMORY_WINDOW_TURNS", 1))
        self.summary_model.reply = ""
        for turn in range(1, 5):
            self.assertEqual(self.ask(f"第{turn}轮"), f"turns={turn}")
        self.assertEqual(len(self.humans()), 4)
        self.assertEqual(len(self.state().values["messages"]), 8)
        self.assertEqual(self.summary_of().status_code, 404)


if __name__ == "__main__":
    unittest.main()
