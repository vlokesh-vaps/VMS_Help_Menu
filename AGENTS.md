# AGENTS.md - Developer & AI Agent Guidelines

Welcome to the **VMS_Help_Menu** (VAPSAI) repository. This document serves as the primary technical specification, operational guide, and rulebook for AI coding agents and developers working on this codebase.

---

## 1. Project Overview & Core Mission

**VMS_Help_Menu** is a specialized, production-ready **Pure Retrieval-Augmented Generation (RAG) Chatbot** designed to answer questions strictly from the VMS IssueManager knowledge base (`KB_PDF/VMS_IssueManager_Chatbot_KnowledgeBase.pdf`).

### Non-Negotiable Invariants
- **Pure RAG Focus**: This system is dedicated exclusively to accurate, grounded question-answering. Do **NOT** add lead collection forms, contact collection funnels, sales qualification gates, or marketing prompts.
- **Strict Grounding**: The LLM must answer questions using retrieved context from the knowledge base. If context is missing or irrelevant, it must gracefully inform the user rather than hallucinating.
- **Centralized Configuration**: Default thresholds, model identifiers, paths, and limits reside in `src/config.py`; administrator-editable runtime values are validated and atomically persisted by `src/admin/config_service.py`. Secrets remain in `.env` and are never persisted in admin configuration.

---

## 2. System Architecture & Directory Structure

The project follows a clean, modular architecture separating retrieval, API handling, storage, and utility scripts:

```
VMS_Help_Menu/
├── src/                                # Main application package
│   ├── __init__.py                     # Package init
│   ├── config.py                       # Single source of truth for configuration & constants
│   ├── core/                           # Core RAG engine
│   │   ├── __init__.py
│   │   ├── rag.py                      # Main pipeline (answer_question, hybrid_search, chat)
│   │   ├── retrievers.py               # BM25Index, VectorRetriever, BM25Retriever
│   │   ├── prompts.py                  # Prompt templates, formatting, query classification
│   │   └── tools.py                    # Deterministic live-information tools (for example, current time)
│   ├── api/                            # REST API service layer
│   │   ├── __init__.py
│   │   ├── app.py                      # FastAPI app initialization, middleware, routes
│   │   └── schemas.py                  # Pydantic schemas (ChatRequest, ChatResponse)
│   ├── storage/                        # Persistence & external data integrations
│   │   ├── __init__.py
│   │   ├── cache.py                    # Exact & semantic response caching
│   │   ├── vector_db.py                # Chroma vector store loading and persistence
│   │   └── datastore.py                # External VMS conversation logger (HTTP API)
│   └── utils/                          # Cross-cutting utilities
│       ├── __init__.py
│       └── logging.py                  # Structured console and file logger
├── scripts/                            # Operational & CLI scripts
│   ├── __init__.py
│   ├── build_kb.py                     # Ingests PDF and generates Chroma vector DB
│   └── cli_chat.py                     # Interactive terminal chat interface
├── data/                               # Data persistence (ignored or runtime managed)
│   ├── chroma_db/                      # Chroma persistent SQLite & parquet files
│   ├── cache/                          # Exact/semantic cache (`chat_cache.json`, `bm25_index.pkl`)
│   └── logs/                           # System and conversation logs (`chat.log`)
├── KB_PDF/                             # Raw knowledge base PDF documentation
├── app.py                              # Root backward-compatible FastAPI entry point
├── main.py                             # Root backward-compatible CLI chat entry point
├── requirements.txt                    # Project Python dependencies
├── Dockerfile                          # Container specification
├── docker-compose.yml                  # Service orchestration (app + optional services)
├── .env                                # Local environment secrets (e.g. GROQ_API_KEY)
└── README.md                           # User-facing documentation
```

---

## 3. Technology Stack & External Services

| Component | Technology | Details |
|---|---|---|
| **Language** | Python 3.10+ | Strict type hints, modern syntax |
| **API Framework** | FastAPI + Uvicorn | Asynchronous background tasks, CORS enabled |
| **Data Validation** | Pydantic v2 | Request/Response payload validation |
| **LLM Inference** | Groq API (`langchain-groq`) | Model: `openai/gpt-oss-20b` |
| **Embeddings** | Ollama (`langchain-ollama`) | Model: `embeddinggemma:latest` |
| **Vector Store** | ChromaDB (`langchain-chroma`) | Persisted in `data/chroma_db/` |
| **Keyword Search** | Custom BM25 (`rank-bm25` / in-memory) | Persisted in `data/cache/bm25_index.pkl` |
| **Document Processing** | PyMuPDF (`fitz`), LangChain Splitters | RecursiveCharacterTextSplitter |
| **Live Tools** | LangChain tools + Python standard library | Current-time tool using configured IANA timezone |
| **Datastore Logging** | Requests / FastAPI BackgroundTasks | Non-blocking async webhook to VMS staging |

---

## 4. Environment Setup & Configuration

### Prerequisites
- Python 3.10+ installed.
- Ollama service running locally with model `embeddinggemma:latest` pulled (`ollama pull embeddinggemma:latest`).
- A valid Groq API key set in `.env`.

### Environment Variables (`.env`)
```bash
GROQ_API_KEY=gsk_your_groq_api_key_here

# Optional timezone for live time requests; defaults to Asia/Kolkata
CHAT_TIMEZONE=Asia/Kolkata
```

### Virtual Environment Activation (Windows)
```powershell
# PowerShell
.venv\Scripts\Activate.ps1

# Install / update dependencies
pip install -r requirements.txt
```

---

## 5. Development & Operational Workflows

### 1. Ingest Knowledge Base & Build Vector DB
Whenever the PDF documentation in `KB_PDF/` is updated or when initializing the database for the first time:
```powershell
python scripts/build_kb.py
```
*Note: This parses `KB_PDF/VMS_IssueManager_Chatbot_KnowledgeBase.pdf`, chunks text, computes embeddings using Ollama, and rebuilds `data/chroma_db`.*

### 2. Run the REST API Server
```powershell
# Using the root launcher
python app.py

# Or directly with Uvicorn (supports live reload during development)
uvicorn src.api.app:app --host 0.0.0.0 --port 5009 --reload --proxy-headers
```
- Chat UI: `GET http://localhost:5009/` or `GET http://localhost:5009/aichat/`
- Health Check: `GET http://localhost:5009/api/health`
- Chat Webhook: `POST http://localhost:5009/api/webhook/chat`
  ```json
  {
    "user_id": "user123",
    "session_id": "session-xyz",
    "question": "How do I create a ticket in VMS?"
  }
  ```

### 3. Interactive CLI Chat
For fast debugging and testing retrieval loops in the console:
```powershell
python main.py
# or
python scripts/cli_chat.py
```

### 4. Docker Deployment
```powershell
docker compose up -d --build
```

---

## 6. Code Style & Engineering Standards

### Absolute Imports
Always use absolute imports rooted at `src.`:
```python
# CORRECT
from src.config import PERSIST_DIRECTORY, CHAT_MODEL
from src.core.rag import answer_question
from src.utils.logging import log_step, log_error

# INCORRECT
from ..config import PERSIST_DIRECTORY
from core.rag import answer_question
```

### Pathlib for Filesystem Operations
This project runs across Windows, macOS, and Linux containers. Always use `pathlib.Path` for path manipulations to prevent platform-specific slash bugs:
```python
# CORRECT
target_file = BASE_DIR / "data" / "cache" / "chat_cache.json"

# INCORRECT
target_file = str(BASE_DIR) + "\\data\\cache\\chat_cache.json"
```

### Type Annotations
All new functions and methods must include Python 3.10+ type hints:
```python
def answer_question(
    question: str,
    llm: Any,
    vector_db: Any,
    bm25_index: Any,
    chat_history: list[dict[str, str]] | None = None,
    cache: dict[str, Any] | None = None,
) -> tuple[str, bool]:
```

### Structured Logging
Do not use raw `print()` statements in core library or API modules (`src/core/`, `src/api/`, `src/storage/`). Use the centralized logger:
```python
from src.utils.logging import log_step, log_error

log_step("Executing hybrid search", query=question)
log_error("Failed to query datastore", exc=err)
```

---

## 7. RAG Pipeline Logic, Tools & Routing Invariants

When working with `src/core/rag.py` or modifying prompts in `src/core/prompts.py`, adhere to this routing hierarchy:

1. **Live Tool Route**: If `classify_query()` detects a current-time request, invoke `src.core.tools.get_current_time`. Do not use the response cache because time responses must remain current.
2. **Exact & Semantic Cache**: Check `src.storage.cache` for non-tool requests. If an exact match or semantic match above `SEMANTIC_CACHE_THRESHOLD` exists, return immediately.
3. **Small Talk / Greeting Route**: If `classify_query()` detects a greeting or non-technical pleasantry, respond with standard greeting instructions without querying vector or BM25 stores.
4. **Direct Content Route**: If query includes instructions with explicit embedded content (`DIRECT_CONTENT_HINTS`), use direct context prompt generation.
5. **Hybrid Retrieval (Vector + BM25)**:
   - Vector retriever fetches `VECTOR_TOP_K` semantic chunks.
   - BM25 retriever fetches `BM25_TOP_K` lexical matches.
   - Results are deduplicated and merged up to `FINAL_TOP_K`.
   - Prompt is generated and streamed/executed via Groq LLM.

Prompt history must remain bounded. `to_langchain_messages()` and `format_history()` keep the newest `MAX_HISTORY_MESSAGES`, cap total history at `MAX_HISTORY_CHARS`, and cap each message at `MAX_HISTORY_MESSAGE_CHARS`. Do not add unbounded conversation history to prompts.

The additive AI Control Center is served at `/admin` and uses `/api/admin/config`, `/api/admin/config/validate`, `/api/admin/config/test`, `/api/admin/providers`, and `/api/admin/health`. Its configuration flow is load → validate → atomically persist → apply. Never return or store API keys through this layer. It must preserve the public chat endpoints and pure-RAG behavior.

### Admin Control Center Reference

The administrator UI is available at both URLs below. Both routes use the same protected page and must remain equivalent:

- `GET /admin`
- `GET /aichat/admin`

The UI is implemented in `static/admin.html`, `static/admin.js`, and `static/admin.css`. The backend routes are implemented in `src/api/admin.py` and are mounted under both `/admin/...` and `/api/admin/...` for compatibility. The preferred browser/API paths are `/api/admin/...`.

The Control Center contains these functional areas:

1. **AI Model Settings**: primary/fallback provider and model, temperature, token limit, and request timeout.
2. **RAG Configuration**: vector top-k, BM25 top-k, final top-k, chunking, similarity, retrieval strategy, and maximum context characters.
3. **Knowledge Base Management**: source status, PDF/DOCX/FAQ/FNQ/TXT/Markdown upload, pasted text content, active/inactive source toggles, and Chroma/BM25 rebuild. Only active sources are included when rebuilding; rebuilds refresh the live vector, BM25, and ensemble retriever state.
4. **Prompt Management**: editable system, RAG, direct-context, greeting, and no-answer prompt values. Prompt values must continue to enforce pure retrieval grounding.
5. **Cache Management**: cache entry statistics, configurable maximum entries, semantic threshold, and complete cache clearing.
6. **System Health**: API, primary LLM, Ollama embeddings, Chroma/vector store, and cache availability.
7. **Security Settings**: authentication mode, configured status, signed-session lifetime, and secure-cookie status. Credential values are never displayed.

Admin API endpoints:

- `GET/PUT /api/admin/config`
- `POST /api/admin/config/validate`
- `POST /api/admin/config/test`
- `GET /api/admin/providers`
- `GET /api/admin/health`
- `GET /api/admin/knowledge-base`
- `GET /api/admin/knowledge-base/{source_id}`
- `POST /api/admin/knowledge-base/upload` (`multipart/form-data`, field `file`)
- `POST /api/admin/knowledge-base/text` (`multipart/form-data`, fields `name`, `content`, `active`)
- `PATCH /api/admin/knowledge-base/{source_id}` (`active` toggle)
- `PUT /api/admin/knowledge-base/{source_id}` (edit source name/content/state)
- `DELETE /api/admin/knowledge-base/{source_id}`
- `POST /api/admin/knowledge-base/rebuild`
- `GET/DELETE /api/admin/cache`
- `GET /api/admin/security`

Admin configuration is stored in `data/admin_config.json` through atomic replacement. New editable values belong in the Pydantic models in `src/admin/schemas.py`, receive safe defaults in `src/admin/config_service.py`, and must be applied to runtime behavior after a successful update. API keys, passwords, and tokens remain exclusively in `.env`; password changes require updating `ADMIN_PASSWORD` and restarting the service. The five-minute signed HttpOnly session rule must not be weakened.

Set `ADMIN_USERNAME` and `ADMIN_PASSWORD` in `.env` to protect the Control Center with HTTP Basic Auth. Successful login creates an HttpOnly signed session cookie that expires 5 minutes from login; expired cookies are rejected even if the browser retains Basic Auth credentials. Set `ADMIN_COOKIE_SECURE=true` for HTTPS. `ADMIN_TOKEN` remains supported as a legacy header-based alternative. Never hardcode credentials in Python, commit secrets, or expose them through the admin API.

---

## 8. Admin Operations

Use the following workflow after changing the knowledge-base PDF:

1. Open `/admin` or `/aichat/admin` and authenticate.
2. Open **Knowledge Base Management** and upload a PDF.
3. Confirm the document status, then select **Rebuild knowledge base**.
4. Confirm **System Health** reports the vector store and embedding service as available.

The rebuild operation is intentionally administrative and may take time because it extracts, chunks, embeds, and persists the document. Do not run it automatically on every server start or public chat request. Cache clearing is also an explicit administrator action and must clear both the in-memory cache and persisted `data/cache/chat_cache.json`. Knowledge-base CRUD must not delete the built-in canonical PDF; it may be deactivated, while uploaded sources may be edited or deleted.

---

## 9. Rules for AI Agents

When implementing changes or debugging issues in this repository:
1. **Never break backward compatibility** with `app.py` and `main.py` entry points.
2. **Do not remove or alter** the pure RAG nature of the assistant. Do not add sales pitches or lead capture hooks.
3. **Check configuration in `src/config.py`** before introducing new parameters or environment keys.
4. **Preserve docstrings and comments** in existing modules unless refactoring specifically demands an update.
5. **Verify file existence and directory paths** before file I/O operations (use `.mkdir(parents=True, exist_ok=True)`).
6. **Keep live tools deterministic and narrowly scoped**. Tool results must not replace knowledge-base retrieval for VMS technical questions.
