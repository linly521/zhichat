"""Rebuild the handbook collection using the configured chunk size and overlap."""

import argparse
from pathlib import Path
import sys

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND / "app"))

from langchain_community.document_loaders import PyPDFLoader

from ai.rag import chromaClient, handbook_chunking


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, default=BACKEND / "resource/EmployeeHandbook.pdf")
    args = parser.parse_args()
    documents = PyPDFLoader(str(args.pdf.resolve())).load()
    chunks = handbook_chunking.split_documents(documents)
    if not chunks:
        raise ValueError("PDF 中没有可索引的文本内容，保留原手册 collection。")
    # Check credentials before removing the old collection.
    chromaClient.get_embeddings()
    chromaClient.reset_collection()
    result = chromaClient.import_documents(chunks)
    print(f"新增 {result['added']} 段，collection 现有 {result['total']} 段")


if __name__ == "__main__":
    main()
