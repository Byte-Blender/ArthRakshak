# data/seed/ingest_pdfs.py
"""
PDF -> LangChain Documents -> PGVector.

Each PDF is loaded into structure-aware `Document`s, tagged with the active
embedding model, and stored through the LangChain PGVector store (which
creates its tables and collection on first use).
"""
import os
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), "../../backend"))

from agents.document_ingest import process_pdf
from agents.embeddings import active_model
from agents.vectorstore import (
    add_documents,
    count_chunks,
    delete_source,
    get_vectorstore,
)
from db.models import init_db

RAW_DOCS_DIR = os.path.join(os.path.dirname(__file__), "../raw_docs")


def ingest_all_pdfs(clear_existing_pdf_chunks: bool = True):
    init_db()
    get_vectorstore()

    pdf_files = [f for f in os.listdir(RAW_DOCS_DIR) if f.lower().endswith(".pdf")]

    if not pdf_files:
        print(f"No PDFs found in {RAW_DOCS_DIR}. Drop some .pdf files there first.")
        return

    model = active_model()
    print(f"Embedding model: {model}")

    for filename in pdf_files:
        filepath = os.path.join(RAW_DOCS_DIR, filename)
        print(f"\nProcessing {filename}...")

        if clear_existing_pdf_chunks:
            deleted = delete_source(filename)
            if deleted:
                print(f"  Cleared {deleted} existing chunks from this file")

        documents = process_pdf(filepath)
        print(f"  Extracted {len(documents)} chunks")
        if len(documents) == 0:
            print("  WARNING: no text extracted")
            continue

        for document in documents:
            document.metadata["source"] = filename
            document.metadata["embedding_model"] = model

        ids = add_documents(documents)
        print(f"  Stored {len(ids)} chunks from {filename}")

    total = count_chunks()
    print(f"\nDone. vector store collection now has {total} total chunks.")


if __name__ == "__main__":
    ingest_all_pdfs()
