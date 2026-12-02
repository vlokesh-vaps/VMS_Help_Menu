"""Knowledge-base source storage and extraction helpers for the admin UI."""

import json
import os
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from src.config import KB_SOURCE_DIR, KB_SOURCES_FILE, PDF_PATH

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".text", ".faq", ".fnq", ".md"}


def _write_sources(sources: list[dict[str, object]]) -> None:
    KB_SOURCES_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = KB_SOURCES_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(sources, indent=2), encoding="utf-8")
    os.replace(temporary, KB_SOURCES_FILE)


def _default_sources() -> list[dict[str, object]]:
    if not PDF_PATH.exists():
        return []
    return [{"id": "canonical-pdf", "name": PDF_PATH.name, "path": str(PDF_PATH), "type": "pdf", "active": True, "created_at": None}]


def load_sources() -> list[dict[str, object]]:
    """Load source metadata, preserving the existing canonical PDF by default."""
    if not KB_SOURCES_FILE.exists():
        sources = _default_sources()
        _write_sources(sources)
        return sources
    try:
        data = json.loads(KB_SOURCES_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _default_sources()
    if not isinstance(data, list):
        return []
    updated = False
    for source in data:
        if (
            isinstance(source, dict)
            and source.get("id") == "canonical-pdf"
            and not Path(str(source.get("path", ""))).exists()
            and PDF_PATH.exists()
        ):
            source["path"] = str(PDF_PATH)
            updated = True
    if updated:
        _write_sources(data)
    return data


def save_upload(filename: str, content: bytes) -> dict[str, object]:
    """Persist an uploaded supported source and return its metadata."""
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ValueError("Supported formats are PDF, DOCX, FAQ/FNQ, TXT, TEXT, or MD")
    if not content:
        raise ValueError("Uploaded content is empty")
    if extension == ".pdf" and not content.startswith(b"%PDF-"):
        raise ValueError("Uploaded file is not a valid PDF")
    source_id = uuid.uuid4().hex
    target = KB_SOURCE_DIR / f"{source_id}{extension}"
    KB_SOURCE_DIR.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    source = {"id": source_id, "name": Path(filename).name, "path": str(target), "type": extension[1:], "active": True, "created_at": datetime.now(timezone.utc).isoformat()}
    sources = load_sources()
    sources.append(source)
    _write_sources(sources)
    return source


def add_text_content(name: str, content: str, active: bool = True) -> dict[str, object]:
    """Persist administrator-entered FAQ/text content as a managed source."""
    if not content.strip():
        raise ValueError("Text content is empty")
    safe_name = Path(name or "admin-content.txt").stem[:80] or "admin-content"
    source = save_upload(f"{safe_name}.txt", content.encode("utf-8"))
    source["active"] = active
    sources = load_sources()
    for item in sources:
        if item["id"] == source["id"]:
            item.update(source)
    _write_sources(sources)
    return source


def set_source_active(source_id: str, active: bool) -> dict[str, object]:
    """Enable or disable a source for the next knowledge-base rebuild."""
    sources = load_sources()
    for source in sources:
        if source.get("id") == source_id:
            source["active"] = active
            _write_sources(sources)
            return source
    raise KeyError(source_id)


def update_source(source_id: str, name: str | None = None, content: str | None = None, active: bool | None = None) -> dict[str, object]:
    """Update editable source metadata and text content."""
    sources = load_sources()
    for source in sources:
        if source.get("id") != source_id:
            continue
        path = Path(str(source["path"]))
        if name is not None and name.strip():
            source["name"] = Path(name).name
        if active is not None:
            source["active"] = active
        if content is not None:
            if path.suffix.lower() not in {".txt", ".text", ".faq", ".fnq", ".md"}:
                raise ValueError("Only text and FAQ sources can be edited in the admin UI")
            if not content.strip():
                raise ValueError("Text content is empty")
            path.write_text(content, encoding="utf-8")
        _write_sources(sources)
        return source
    raise KeyError(source_id)


def get_source(source_id: str) -> dict[str, object]:
    """Return one source and its text content when it is editable."""
    for source in load_sources():
        if source.get("id") == source_id:
            result = dict(source)
            path = Path(str(source["path"]))
            if path.suffix.lower() in {".txt", ".text", ".faq", ".fnq", ".md"} and path.exists():
                result["content"] = path.read_text(encoding="utf-8", errors="replace")
            return result
    raise KeyError(source_id)


def delete_source(source_id: str) -> None:
    """Delete an uploaded source; the canonical PDF can only be deactivated."""
    if source_id == "canonical-pdf":
        raise ValueError("The canonical knowledge-base PDF cannot be deleted; deactivate it instead")
    sources = load_sources()
    for index, source in enumerate(sources):
        if source.get("id") != source_id:
            continue
        path = Path(str(source.get("path", "")))
        if path.exists() and KB_SOURCE_DIR in path.parents:
            path.unlink()
        sources.pop(index)
        _write_sources(sources)
        return
    raise KeyError(source_id)


def active_sources() -> list[dict[str, object]]:
    """Return active sources whose files still exist."""
    return [source for source in load_sources() if source.get("active") and Path(str(source.get("path", ""))).exists()]


def extract_source_documents(source: dict[str, object]) -> list[Any]:
    """Extract LangChain documents from one active source."""
    from langchain_core.documents import Document
    import pymupdf4llm

    path = Path(str(source["path"]))
    extension = path.suffix.lower()
    if extension == ".pdf":
        pages = pymupdf4llm.to_markdown(str(path), page_chunks=True)
        return [Document(page_content=item.get("text", "").strip(), metadata={"source": str(path), "page": item.get("metadata", {}).get("page", 0) + 1, "source_id": source["id"]}) for item in pages if item.get("text", "").strip()]
    if extension == ".docx":
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml")
        root = ElementTree.fromstring(xml)
        namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paragraphs = ["".join(node.text or "" for node in paragraph.iter(namespace + "t")).strip() for paragraph in root.iter(namespace + "p")]
        text = "\n".join(value for value in paragraphs if value)
    else:
        text = path.read_text(encoding="utf-8", errors="replace")
    return [Document(page_content=text, metadata={"source": str(path), "source_id": source["id"]})] if text.strip() else []
