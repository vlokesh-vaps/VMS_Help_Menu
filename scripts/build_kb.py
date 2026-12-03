"""Build the vector database from active PDF, DOCX, FAQ, and text sources."""

import gc
import os
import shutil
import tempfile
from pathlib import Path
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
    chunk_size = PDF_CHUNK_SIZE
    chunk_overlap = PDF_CHUNK_OVERLAP
    try:
        from src.admin.config_service import load_config

        rag_cfg = load_config().rag
        chunk_size = rag_cfg.chunk_size
        chunk_overlap = rag_cfg.chunk_overlap
    except (OSError, ValueError):
        pass
    text_splitter = MarkdownTextSplitter(chunk_size=chunk_size, chunk_overlap=chunk_overlap)
    chunks = text_splitter.split_documents(documents)
    print(f"Loaded {len(documents)} source documents -> created {len(chunks)} chunks.")
    embedding_model = OllamaEmbeddings(model=EMBEDDING_MODEL, base_url=OLLAMA_BASE_URL)
    PERSIST_DIRECTORY.parent.mkdir(parents=True, exist_ok=True)
    staging_directory = Path(tempfile.mkdtemp(
        prefix=f"{PERSIST_DIRECTORY.name}.building-",
        dir=PERSIST_DIRECTORY.parent,
    ))
    try:
        vector_store = Chroma(
            collection_name=COLLECTION_NAME,
            persist_directory=str(staging_directory),
            embedding_function=embedding_model,
        )
        for start in range(0, len(chunks), 16):
            vector_store.add_documents(chunks[start:start + 16])
        if not vector_store.get().get("documents"):
            raise ValueError("Knowledge-base build completed without storing any chunks")
        del vector_store
        gc.collect()

        PERSIST_DIRECTORY.mkdir(parents=True, exist_ok=True)
        staged_database = staging_directory / "chroma.sqlite3"
        expected_names = {item.name for item in staging_directory.iterdir()}
        for item in staging_directory.iterdir():
            destination = PERSIST_DIRECTORY / item.name
            if item.name == "chroma.sqlite3":
                continue
            if item.is_dir():
                shutil.copytree(item, destination, dirs_exist_ok=True)
            else:
                shutil.copy2(item, destination)

        temporary_fd, temporary_database_name = tempfile.mkstemp(
            prefix=".chroma.sqlite3-",
            dir=PERSIST_DIRECTORY,
        )
        os.close(temporary_fd)
        temporary_database = Path(temporary_database_name)
        try:
            shutil.copy2(staged_database, temporary_database)
            os.replace(temporary_database, PERSIST_DIRECTORY / "chroma.sqlite3")
        finally:
            if temporary_database.exists():
                temporary_database.unlink()

        for item in PERSIST_DIRECTORY.iterdir():
            if item.name not in expected_names:
                if item.is_dir():
                    shutil.rmtree(item)
                else:
                    item.unlink()
    finally:
        if staging_directory.exists():
            shutil.rmtree(staging_directory)

    print(f"[OK] Vector DB saved to {PERSIST_DIRECTORY.resolve()} in collection '{COLLECTION_NAME}'.")


if __name__ == "__main__":
    build_vector_store()
