"""Query the configured handbook index. This calls the configured embedding service."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app"))
from ai.rag.chromaClient import get_vector_store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query", nargs="?", default="welfare")
    parser.add_argument("-k", type=int, default=5)
    args = parser.parse_args()
    for document in get_vector_store().similarity_search(args.query, k=args.k):
        print(document.metadata)
        print(document.page_content)
        print()


if __name__ == "__main__":
    main()
