"""Build the vector database from active PDF, DOCX, FAQ, and text sources."""

import shutil
from typing import Any

from langchain_chroma import Chroma
from langchain_ollama import OllamaEmbeddings
from langchain_text_splitters import MarkdownTextSplitter

from src.admin.knowledge_service import active_sources, extract_source_documents
from src.config import (
    COLLECTION_NAME,
    EMBEDDING_MODEL,
    OLLAMA_BASE_URL,
    PDF_CHUNK_OVERLAP,
    PDF_CHUNK_SIZE,
    PERSIST_DIRECTORY,
)


def load_knowledge_documents() -> list[Any]:
    """Extract documents from every active administrator-managed source."""
    PERSIST_DIRECTORY.parent.mkdir(parents=True, exist_ok=True)
    sources = active_sources()
    if not sources:
        raise FileNotFoundError("No active knowledge-base sources are available")
    documents = []
    for source in sources:
        documents.extend(extract_source_documents(source))
    if not documents:
        raise ValueError("All active knowledge-base sources were empty")
    return documents


def load_pdf_documents() -> list[Any]:
    """Backward-compatible alias for callers that used the original PDF loader."""
    return load_knowledge_documents()


def build_vector_store() -> None:
    """Build and persist Chroma from all active knowledge-base sources."""
    documents = load_knowledge_documents()
    text_splitter = MarkdownTextSplitter(chunk_size=PDF_CHUNK_SIZE, chunk_overlap=PDF_CHUNK_OVERLAP)
    chunks = text_splitter.split_documents(documents)
    print(f"Loaded {len(documents)} source documents -> created {len(chunks)} chunks.")
    embedding_model = OllamaEmbeddings(model=EMBEDDING_MODEL, base_url=OLLAMA_BASE_URL)
    if PERSIST_DIRECTORY.exists():
        shutil.rmtree(PERSIST_DIRECTORY)
    PERSIST_DIRECTORY.mkdir(parents=True, exist_ok=True)
    Chroma.from_documents(
        documents=chunks,
        embedding=embedding_model,
        collection_name=COLLECTION_NAME,
        persist_directory=str(PERSIST_DIRECTORY),
    )
    print(f"[OK] Vector DB saved to {PERSIST_DIRECTORY.resolve()} in collection '{COLLECTION_NAME}'.")


if __name__ == "__main__":
    build_vector_store()
