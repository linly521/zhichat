"""Offline rebuild orchestration tests; all PDF, model and index I/O is mocked."""

from contextlib import ExitStack, redirect_stdout
import importlib.util
from io import StringIO
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call, patch


SCRIPT = Path(__file__).resolve().parent / "rag" / "rebuild_index.py"


class HandbookRebuildTests(unittest.TestCase):
    def setUp(self):
        self.resources = ExitStack()
        self.addCleanup(self.resources.close)
        self.resources.enter_context(patch.object(sys, "path", sys.path.copy()))
        self.resources.enter_context(patch(
            "socket.getaddrinfo", side_effect=AssertionError("Rebuild tests must stay offline"),
        ))
        # Delay application imports until discovery prepares disposable settings.
        spec = importlib.util.spec_from_file_location("_offline_handbook_rebuild", SCRIPT)
        self.script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.script)
        self.documents = [object()]
        self.chunks = [object(), object()]
        self.loader = Mock()
        self.loader.load.return_value = self.documents
        self.pdf_loader = self.resources.enter_context(patch.object(
            self.script, "PyPDFLoader", return_value=self.loader,
        ))
        self.split = self.resources.enter_context(patch.object(
            self.script.handbook_chunking, "split_documents", return_value=self.chunks,
        ))
        self.embeddings = self.resources.enter_context(patch.object(
            self.script.chromaClient, "get_embeddings",
        ))
        self.reset = self.resources.enter_context(patch.object(
            self.script.chromaClient, "reset_collection",
        ))
        self.import_documents = self.resources.enter_context(patch.object(
            self.script.chromaClient, "import_documents", return_value={"added": 2, "total": 2},
        ))
        self.resources.enter_context(patch.object(
            self.script.chromaClient.chromadb, "PersistentClient",
            side_effect=AssertionError("Rebuild tests cannot open an index"),
        ))

    def run_script(self, *arguments):
        output = StringIO()
        with patch.object(sys, "argv", [str(SCRIPT), *arguments]), redirect_stdout(output):
            self.script.main()
        return output.getvalue()

    def test_default_pdf_is_prepared_before_reset_and_import(self):
        operations = Mock()
        for name, operation in (
            ("load", self.loader.load), ("split", self.split),
            ("credentials", self.embeddings), ("reset", self.reset),
            ("import_documents", self.import_documents),
        ):
            operations.attach_mock(operation, name)

        output = self.run_script()

        self.pdf_loader.assert_called_once_with(str(
            (self.script.BACKEND / "resource" / "EmployeeHandbook.pdf").resolve(),
        ))
        self.assertEqual(operations.mock_calls, [
            call.load(), call.split(self.documents), call.credentials(),
            call.reset(), call.import_documents(self.chunks),
        ])
        self.assertEqual(output, "新增 2 段，collection 现有 2 段\n")

    def test_pdf_option_overrides_the_default_path(self):
        path = Path("alternate-handbook.pdf")

        self.run_script("--pdf", str(path))

        self.pdf_loader.assert_called_once_with(str(path.resolve()))

    def test_preparation_failure_preserves_the_existing_collection(self):
        for stage in (self.loader.load, self.split, self.embeddings):
            with self.subTest(stage=stage), patch.object(
                stage, "side_effect", ValueError("preparation failed"),
            ):
                with self.assertRaisesRegex(ValueError, "preparation failed"):
                    self.run_script()
                self.reset.assert_not_called()
                self.import_documents.assert_not_called()

    def test_empty_pdf_preserves_the_existing_collection(self):
        self.split.return_value = []

        with self.assertRaises(ValueError):
            self.run_script()

        self.embeddings.assert_not_called()
        self.reset.assert_not_called()
        self.import_documents.assert_not_called()


if __name__ == "__main__":
    unittest.main()
