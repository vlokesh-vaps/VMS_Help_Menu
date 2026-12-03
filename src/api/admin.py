"""FastAPI routes for the internal AI Control Center."""

import os
import time
import secrets
import hashlib
import hmac
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, Response, UploadFile, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from langchain_groq import ChatGroq

from src.admin.config_service import load_config, update_config, validate_config
from src.admin.health_service import check_health
from src.admin.knowledge_service import add_text_content, delete_source, get_source, load_sources, save_upload, set_source_active, update_source
from src.admin.provider_service import supported_providers
from src.admin.schemas import (
    AdminConfig,
    AdminConfigUpdate,
    ConfigTestRequest,
    ConfigValidationRequest,
    KnowledgeBaseSourceUpdate,
    ProvidersResponse,
)
from src.config import (
    ADMIN_COOKIE_SECURE,
    ADMIN_PASSWORD,
    ADMIN_SESSION_TTL_SECONDS,
    ADMIN_TOKEN,
    ADMIN_USERNAME,
    CACHE_FILE,
    PERSIST_DIRECTORY,
)
from src.core.rag import answer_question
from src.core.retrievers import create_ensemble_retriever
from src.utils.logging import log_error, log_step

basic_security = HTTPBasic(auto_error=False)
SESSION_COOKIE_NAME = "admin_session"


def _session_secret() -> str:
    """Use the configured credential material to sign the short-lived session."""
    return ADMIN_PASSWORD or ADMIN_TOKEN


def _session_signature(timestamp: str) -> str:
    """Create a tamper-resistant signature for a session timestamp."""
    return hmac.new(
        _session_secret().encode("utf-8"), timestamp.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def _valid_session(value: str | None) -> bool:
    """Validate the signed session cookie and fixed login lifetime."""
    if not value or not _session_secret():
        return False
    try:
        timestamp, signature = value.split(".", maxsplit=1)
        issued_at = int(timestamp)
    except (ValueError, AttributeError):
        return False
    expected_signature = _session_signature(timestamp)
    age = int(time.time()) - issued_at
    return (
        0 <= age < ADMIN_SESSION_TTL_SECONDS
        and secrets.compare_digest(signature, expected_signature)
    )


def require_admin_access(
    request: Request,
    response: Response,
    credentials: HTTPBasicCredentials | None = Depends(basic_security),
    x_admin_token: str | None = Header(default=None),
) -> None:
    """Protect admin routes with a fixed five-minute signed login session."""
    existing_session = request.cookies.get(SESSION_COOKIE_NAME)
    if existing_session:
        if _valid_session(existing_session):
            return
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Admin session expired; authenticate again",
            headers={"WWW-Authenticate": "Basic"},
        )

    if ADMIN_TOKEN and x_admin_token is not None:
        if secrets.compare_digest(x_admin_token, ADMIN_TOKEN):
            pass
        else:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid admin token")
    elif ADMIN_USERNAME and ADMIN_PASSWORD:
        valid_user = secrets.compare_digest(credentials.username, ADMIN_USERNAME) if credentials else False
        valid_password = secrets.compare_digest(credentials.password, ADMIN_PASSWORD) if credentials else False
        if not (valid_user and valid_password):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Admin username or password is incorrect",
                headers={"WWW-Authenticate": "Basic"},
            )
    elif ADMIN_TOKEN and not secrets.compare_digest(x_admin_token or "", ADMIN_TOKEN):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid admin token")
    elif not (ADMIN_USERNAME and ADMIN_PASSWORD) and not ADMIN_TOKEN:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Admin authentication is not configured")

    if _session_secret():
        issued_at = str(int(time.time()))
        response.set_cookie(
            SESSION_COOKIE_NAME,
            f"{issued_at}.{_session_signature(issued_at)}",
            max_age=ADMIN_SESSION_TTL_SECONDS,
            httponly=True,
            secure=ADMIN_COOKIE_SECURE,
            samesite="lax",
        )


router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin_access)],
)


def _reload_runtime(app: Any, config: AdminConfig) -> None:
    """Apply validated runtime settings without changing the public chat contract."""
    if hasattr(app.state, "vector_db") and hasattr(app.state, "bm25_index"):
        app.state.ensemble_retriever = create_ensemble_retriever(
            app.state.vector_db,
            app.state.bm25_index,
            vector_top_k=config.rag.vector_top_k,
            bm25_top_k=config.rag.bm25_top_k,
            final_top_k=config.rag.final_top_k,
        )
    if config.models.primary_provider == "groq" and config.models.primary_enabled:
        app.state.llm = ChatGroq(
            groq_api_key=os.getenv("GROQ_API_KEY"),
            model_name=config.models.primary_model,
            temperature=config.models.temperature,
            max_tokens=config.models.max_tokens,
            timeout=config.models.request_timeout,
        )


@router.get("/config", response_model=AdminConfig)
def get_admin_config() -> AdminConfig:
    """Return validated configuration without secrets."""
    try:
        return load_config()
    except ValueError as exc:
        raise HTTPException(status_code=500, detail="Admin configuration is invalid") from exc


@router.put("/config", response_model=AdminConfig)
def put_admin_config(payload: AdminConfigUpdate, request: Request) -> AdminConfig:
    """Validate, atomically save, and apply a partial configuration update."""
    try:
        config = update_config(payload)
        _reload_runtime(request.app, config)
        log_step("ADMIN_CONFIG_UPDATED", version=config.version)
        return config
    except (OSError, ValueError) as exc:
        log_error("ADMIN_CONFIG_UPDATE_FAILED", exc)
        raise HTTPException(status_code=422, detail="Configuration validation failed") from exc


@router.post("/config/validate", response_model=AdminConfig)
def validate_admin_config(payload: ConfigValidationRequest) -> AdminConfig:
    """Validate a proposed complete configuration without persisting it."""
    try:
        return validate_config(payload.config)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Configuration validation failed") from exc


@router.post("/config/test")
def test_admin_config(payload: ConfigTestRequest, request: Request) -> dict[str, object]:
    """Execute a real retrieval/LLM test in memory without persisting settings."""
    started = time.perf_counter()
    try:
        config = validate_config(payload.config) if payload.config else load_config()
        vector_db = request.app.state.vector_db
        bm25_index = request.app.state.bm25_index
        ensemble = create_ensemble_retriever(
            vector_db,
            bm25_index,
            vector_top_k=config.rag.vector_top_k,
            bm25_top_k=config.rag.bm25_top_k,
            final_top_k=config.rag.final_top_k,
        )
        docs = ensemble.invoke(payload.question)
        answer = answer_question(
            vector_db=vector_db,
            bm25_index=bm25_index,
            llm=request.app.state.llm,
            cache={},
            chat_history=[],
            question=payload.question,
            ensemble_retriever=ensemble,
        )
        return {
            "test_configuration": True,
            "not_applied_to_production": True,
            "provider": config.models.primary_provider,
            "model": config.models.primary_model,
            "retrieved_chunks": len(docs),
            "retrieved_pages": [doc.metadata.get("page", "unknown") for doc in docs],
            "response": answer,
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
    except Exception as exc:
        log_error("ADMIN_CONFIG_TEST_FAILED", exc)
        raise HTTPException(status_code=503, detail="Configuration test could not be completed") from exc


@router.get("/providers", response_model=ProvidersResponse)
def get_providers() -> ProvidersResponse:
    """Return backend-supported providers and model identifiers."""
    return ProvidersResponse(providers=supported_providers())


@router.get("/health")
def get_admin_health(request: Request) -> dict[str, object]:
    """Return real, failure-tolerant component health information."""
    try:
        config = load_config()
    except ValueError:
        config = None
    return check_health(request.app.state, config)


@router.get("/knowledge-base")
def get_knowledge_base_status() -> dict[str, object]:
    """Return document metadata used by the Knowledge Base panel."""
    sources = load_sources()
    return {"sources": sources, "active_count": sum(1 for source in sources if source.get("active")), "total_count": len(sources), "vector_db_exists": PERSIST_DIRECTORY.exists()}


@router.post("/knowledge-base/upload")
async def upload_knowledge_base(file: UploadFile = File(...)) -> dict[str, object]:
    """Add a PDF, DOCX, FAQ/FNQ, text, or Markdown source."""
    try:
        source = save_upload(file.filename or "knowledge-source.txt", await file.read())
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    log_step("ADMIN_KB_UPLOADED", filename=file.filename, source_id=source["id"])
    return {**get_knowledge_base_status(), "source": source}


@router.post("/knowledge-base/text")
def add_knowledge_text(name: str = Form("admin-content"), content: str = Form(...), active: bool = Form(True)) -> dict[str, object]:
    """Add administrator-entered FAQ or plain-text content."""
    try:
        source = add_text_content(name, content, active)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**get_knowledge_base_status(), "source": source}


@router.patch("/knowledge-base/{source_id}")
def toggle_knowledge_source(source_id: str, active: bool = Form(...)) -> dict[str, object]:
    """Toggle whether a source participates in the next rebuild."""
    try:
        source = set_source_active(source_id, active)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Knowledge-base source not found") from exc
    return {**get_knowledge_base_status(), "source": source}


@router.get("/knowledge-base/{source_id}")
def read_knowledge_source(source_id: str) -> dict[str, object]:
    """Read one source and editable text content when applicable."""
    try:
        return get_source(source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Knowledge-base source not found") from exc


@router.put("/knowledge-base/{source_id}")
def edit_knowledge_source(source_id: str, payload: KnowledgeBaseSourceUpdate) -> dict[str, object]:
    """Update a source name, text content, or active state."""
    try:
        source = update_source(source_id, payload.name, payload.content, payload.active)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Knowledge-base source not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**get_knowledge_base_status(), "source": source}


@router.delete("/knowledge-base/{source_id}")
def remove_knowledge_source(source_id: str) -> dict[str, object]:
    """Delete an uploaded source from the managed source registry."""
    try:
        delete_source(source_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Knowledge-base source not found") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return get_knowledge_base_status()


@router.post("/knowledge-base/rebuild")
def rebuild_knowledge_base(request: Request) -> dict[str, object]:
    """Rebuild Chroma/BM25 from active sources and refresh live app state."""
    if not load_sources():
        raise HTTPException(status_code=422, detail="No knowledge-base sources are configured")
    try:
        from scripts.build_kb import build_vector_store
        from src.core.retrievers import load_bm25_index
        from src.storage.vector_db import load_vector_store

        build_vector_store()
        request.app.state.vector_db = load_vector_store()
        request.app.state.bm25_index = load_bm25_index(request.app.state.vector_db)
        config = load_config()
        request.app.state.ensemble_retriever = create_ensemble_retriever(
            request.app.state.vector_db, request.app.state.bm25_index,
            vector_top_k=config.rag.vector_top_k, bm25_top_k=config.rag.bm25_top_k,
            final_top_k=config.rag.final_top_k,
        )
        log_step("ADMIN_KB_REBUILT")
        return {**get_knowledge_base_status(), "rebuilt": True}
    except Exception as exc:
        log_error("ADMIN_KB_REBUILD_FAILED", exc)
        raise HTTPException(status_code=503, detail="Knowledge base rebuild failed") from exc


@router.get("/cache")
def get_cache_status(request: Request) -> dict[str, object]:
    """Return cache counts and configured limits without exposing cached answers."""
    cache = getattr(request.app.state, "cache", {}) or {}
    try:
        max_entries = load_config().performance.max_cache_entries
    except ValueError:
        max_entries = 200
    return {"entries": len(cache), "max_entries": max_entries, "file": str(CACHE_FILE), "exists": CACHE_FILE.exists()}


@router.delete("/cache")
def clear_cache(request: Request) -> dict[str, object]:
    """Clear in-memory and persisted response cache."""
    request.app.state.cache = {}
    if CACHE_FILE.exists():
        CACHE_FILE.unlink()
    log_step("ADMIN_CACHE_CLEARED")
    return {"cleared": True, "entries": 0}


@router.get("/security")
def get_security_status() -> dict[str, object]:
    """Expose safe security metadata; credential values are never returned."""
    return {
        "username_configured": bool(ADMIN_USERNAME),
        "password_configured": bool(ADMIN_PASSWORD),
        "auth_mode": "basic_session" if ADMIN_USERNAME and ADMIN_PASSWORD else ("legacy_token" if ADMIN_TOKEN else "not_configured"),
        "session_ttl_seconds": ADMIN_SESSION_TTL_SECONDS,
        "cookie_secure": ADMIN_COOKIE_SECURE,
        "password_management": "Set ADMIN_PASSWORD in .env and restart the service.",
    }


@router.post("/logout")
def admin_logout(response: Response) -> dict[str, bool]:
    """Clear the signed admin session cookie."""
    response.delete_cookie(SESSION_COOKIE_NAME, httponly=True, secure=ADMIN_COOKIE_SECURE, samesite="lax")
    return {"logged_out": True}
