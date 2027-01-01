"""Import the handbook once; repeated imports skip identical chunks."""
import argparse
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND / "app"))

from langchain_community.document_loaders import PyPDFLoader
from ai.rag import handbook_chunking
from ai.rag.chromaClient import import_documents


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", nargs="?", type=Path, default=BACKEND / "resource/EmployeeHandbook.pdf")
    args = parser.parse_args()
    documents = PyPDFLoader(str(args.pdf.resolve())).load()
    chunks = handbook_chunking.split_documents(documents)
    result = import_documents(chunks)
    print(f"Added {result['added']} chunks; collection contains {result['total']} chunks.")


if __name__ == "__main__":
    main()
