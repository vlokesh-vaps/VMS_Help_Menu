"""Core RAG (Retrieval Augmented Generation) pipeline built using LangChain methods."""

import os
import re
import time
from typing import Any

from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_core.output_parsers import StrOutputParser
from langchain_core.runnables import RunnableParallel
from langchain_groq import ChatGroq

from src.config import (
    CHAT_MODEL,
    FINAL_TOP_K,
    LLM_MAX_TOKENS,
    LLM_TEMPERATURE_CHAT,
    MAX_CONTEXT_CHARS,
    MAX_HISTORY_MESSAGES,
)
from src.core.leave import fetch_online_leave, format_leave_details
from src.core.prompts import (
    active_guardrail_text,
    active_response_text,
    build_active_direct_prompt,
    build_active_qa_prompt,
    build_contextualized_query,
    classify_query,
    has_time_request,
    is_followup_query,
    is_leave_query,
    split_subquestions,
    to_langchain_messages,
)
from src.core.retrievers import (
    BM25Index,
    BM25Retriever,
    EnsembleRetriever,
    VectorRetriever,
    create_ensemble_retriever,
    load_bm25_index,
)
from src.core.tools import call_time_tool
from src.core.vms_routes import normalize_vms_links_in_text
from src.storage.cache import get_cached_answer, update_cache
from src.storage.vector_db import load_vector_store
from src.utils.logging import log_error, log_step

LOW_CONFIDENCE_CACHE_PATTERNS = (
    "sorry, i missed something",
    "could not find anything relevant",
    "not able to find",
    "unable to find",
    "do not have enough information",
    "don't have enough information",
    "not present in the provided content",
    "not available in the context",
    "i don't have information about that in the official vms documentation",
    "i don't have information about that in the vms knowledge base",
)


_DEBUG_LEAK_PATTERN = re.compile(
    r"\s*\((?:path not listed[^)]*|no explicit path given[^)]*)\)",
    re.IGNORECASE,
)
_CONTROLLER_NAME_PATTERN = re.compile(r"\b[A-Za-z0-9_]+Controller\b")


def _sanitize_user_response(text: str) -> str:
    """Remove leaked internal controller names and RAG debug notes from user-facing text."""
    cleaned = _DEBUG_LEAK_PATTERN.sub("", text)
    cleaned = _CONTROLLER_NAME_PATTERN.sub("the corresponding VMS screen", cleaned)
    return cleaned.strip()


def _live_personal_fallback_message() -> str:
    """Return a grounded response for live personal/count queries without hallucinating."""
    return normalize_vms_links_in_text(
        "I cannot view your live personal tasks, counts, or leave balances directly because I only have access to VMS documentation.\n\n"
        "You can check your live items directly in VMS:\n"
        "- **Pending / Assigned Tasks:** [Open Complaints Task List in VMS](https://vms.vapstech.com/#/app/ISM_ComplaintsTaskList/1) or **Assigned Task** on your [ISM Dashboard](https://vms.vapstech.com/#/app/ISMDashboard/)\n"
        "- **Task Counts & Status:** [Open Issue Reports in VMS](https://vms.vapstech.com/#/app/ISM_Reports/1)\n"
        "- **Daily Report Status:** Open **ISM Daily Report Generation** in VMS"
    )
def _is_low_confidence_cached_answer(answer: str) -> bool:
    """Return True for cached fallback answers that should not block retrieval."""
    normalized_answer = " ".join(answer.lower().split())
    return any(pattern in normalized_answer for pattern in LOW_CONFIDENCE_CACHE_PATTERNS)


def format_context_docs(docs: list[Document]) -> str:
    """
    Format retrieved LangChain documents into bounded context string.

    Args:
        docs: List of retrieved Document objects

    Returns:
        Formatted context string bounded by MAX_CONTEXT_CHARS
    """
    context_limit = MAX_CONTEXT_CHARS
    try:
        from src.admin.config_service import load_config

        context_limit = load_config().rag.max_context_chars
    except (OSError, ValueError):
        pass
    context_parts: list[str] = []
    current_length = 0
    for doc in docs:
        page = doc.metadata.get("page", "unknown")
        part = f"[Page {page}]\n{doc.page_content}"
        if current_length + len(part) > context_limit:
            break
        context_parts.append(part)
        current_length += len(part)

    log_step("CONTEXT_READY", chars=current_length, docs=len(context_parts))
    return "\n\n".join(context_parts)


def build_rag_chain(llm: Any):
    """
    Construct LCEL RAG chain for question answering with context and history.

    Args:
        llm: Language model runnable

    Returns:
        LCEL chain: (input dict -> QA_PROMPT -> llm -> StrOutputParser)
    """
    return (
        RunnableParallel({
            "context": lambda x: format_context_docs(x.get("docs", [])),
            "question": lambda x: x["question"],
            "chat_history": lambda x: x.get("chat_history", []),
        })
        | build_active_qa_prompt()
        | llm
        | StrOutputParser()
    )


def build_direct_chain(llm: Any):
    """
    Construct LCEL chain for direct-context queries.

    Args:
        llm: Language model runnable

    Returns:
        LCEL chain: (input dict -> DIRECT_CONTEXT_PROMPT -> llm -> StrOutputParser)
    """
    return (
        RunnableParallel({
            "question": lambda x: x["question"],
            "chat_history": lambda x: x.get("chat_history", []),
        })
        | build_active_direct_prompt()
        | llm
        | StrOutputParser()
    )


def _retrieve_for_query(retriever: Any, search_query: str) -> list[Document]:
    """Retrieve and deduplicate documents across single or multi-part questions."""
    subquestions = split_subquestions(search_query)
    if len(subquestions) <= 1:
        return retriever.invoke(search_query)

    merged: list[Document] = []
    seen_keys: set[tuple[object, str]] = set()
    for subq in subquestions:
        for doc in retriever.invoke(subq):
            key = (doc.metadata.get("page"), doc.page_content[:160])
            if key not in seen_keys:
                seen_keys.add(key)
                merged.append(doc)
    return merged


def _invoke_with_fallback(chain_builder: Any, llm: Any, payload: dict[str, Any]) -> str:
    """Invoke the primary chain and fall back to configured fallback model on failure."""
    try:
        chain = chain_builder(llm)
        raw_answer = chain.invoke(payload)
        return raw_answer.strip() if isinstance(raw_answer, str) else str(raw_answer).strip()
    except Exception as primary_exc:
        try:
            from src.admin.config_service import load_config

            models_cfg = load_config().models
            if models_cfg.fallback_enabled and models_cfg.fallback_model and models_cfg.fallback_provider == "groq":
                fallback_llm = ChatGroq(
                    groq_api_key=os.getenv("GROQ_API_KEY"),
                    model=models_cfg.fallback_model,
                    temperature=models_cfg.temperature,
                    max_tokens=models_cfg.max_tokens,
                    timeout=models_cfg.request_timeout,
                )
                log_step("LLM_FALLBACK_INVOKED", model=models_cfg.fallback_model)
                chain = chain_builder(fallback_llm)
                raw_answer = chain.invoke(payload)
                return raw_answer.strip() if isinstance(raw_answer, str) else str(raw_answer).strip()
        except Exception as fallback_exc:
            log_error("LLM_FALLBACK_FAILED", fallback_exc)
        raise primary_exc


def hybrid_search(
    vector_retriever: VectorRetriever,
    bm25_retriever: BM25Retriever,
    question: str,
) -> list[Document]:
    """
    Backward-compatible hybrid search using EnsembleRetriever.

    Args:
        vector_retriever: Vector search retriever
        bm25_retriever: BM25 search retriever
        question: User question

    Returns:
        List of top-k merged documents
    """
    ensemble = EnsembleRetriever(
        vector_retriever=vector_retriever,
        bm25_retriever=bm25_retriever,
        final_top_k=FINAL_TOP_K,
    )
    return ensemble.invoke(question)


def answer_question(
    vector_db: Chroma,
    bm25_index: BM25Index,
    llm: ChatGroq,
    cache: dict[str, dict[str, object]],
    chat_history: list[dict[str, str]],
    question: str,
    ensemble_retriever: EnsembleRetriever | None = None,
    mi_id: int | None = None,
    user_id: int | None = None,
) -> str:
    """
    Answer a user question using the LangChain RAG pipeline.

    Multi-route execution:
    1. Live tool route for pure current-time requests
    2. Check exact and semantic response cache (bypassed for follow-ups/live tools)
    3. Handle small talk directly
    4. Handle direct-context requests using LCEL direct chain
    5. Perform history-contextualized & multi-part hybrid retrieval via EnsembleRetriever
    6. Generate grounded answer with LCEL RAG chain

    Args:
        vector_db: Chroma vector database
        bm25_index: BM25 index
        llm: Language model
        cache: Response cache
        chat_history: Conversation history
        question: User question
        ensemble_retriever: Optional pre-initialized EnsembleRetriever

    Returns:
        Grounded AI response
    """
    route = classify_query(question)
    log_step("ROUTE_DECISION", route=route)

    # Live tool results must not be served from the response cache.
    if route == "tool_call":
        tool_start = time.perf_counter()
        answer = call_time_tool()
        tool_latency_ms = int((time.perf_counter() - tool_start) * 1000)
        log_step("TOOL_CALL", tool="get_current_time", latency=f"{tool_latency_ms}ms")
        log_step("VECTOR_SEARCH", latency="0ms", hits=0, source="tool")
        log_step("BM25_SEARCH", latency="0ms", hits=0, source="tool")
        log_step("SEARCH_DONE", latency="0ms", hits=0, source="tool")
        log_step("LLM_RESPONSE", latency="0ms", source="tool")
        return answer

    # Live leave details route when MI_Id & User_Id are provided
    leave_requested = is_leave_query(question) and mi_id is not None and user_id is not None
    if leave_requested and route in ("live_personal", "retrieval"):
        try:
            leave_data = fetch_online_leave(mi_id=mi_id, user_id=user_id)
            leave_summary = format_leave_details(leave_data, question)
            # If user asked purely for their leave details/balance/status, return live data directly.
            norm_q = " ".join(question.lower().split())
            is_policy_combo = any(
                kw in norm_q
                for kw in ("rule", "rules", "policy", "why can't", "how do i", "mandatory", "blocker", "approve")
            )
            if not is_policy_combo:
                log_step("VECTOR_SEARCH", latency="0ms", hits=0, source="leave_api")
                log_step("BM25_SEARCH", latency="0ms", hits=0, source="leave_api")
                log_step("SEARCH_DONE", latency="0ms", hits=0, source="leave_api")
                log_step("LLM_RESPONSE", latency="0ms", source="leave_api")
                return leave_summary
        except Exception as exc:
            log_error("LEAVE_ROUTE_FALLBACK_TO_RAG", exc, mi_id=mi_id, user_id=user_id)
            leave_summary = ""
    else:
        leave_summary = ""

    # Live personal/count queries cannot be answered from static KB docs.
    if route == "live_personal":
        log_step("VECTOR_SEARCH", latency="0ms", hits=0, source="live_personal_guard")
        log_step("BM25_SEARCH", latency="0ms", hits=0, source="live_personal_guard")
        log_step("SEARCH_DONE", latency="0ms", hits=0, source="live_personal_guard")
        log_step("LLM_RESPONSE", latency="0ms", source="live_personal_guard")
        return _live_personal_fallback_message()

    # Determine whether this query is safe to read/write in the shared response cache.
    is_followup = is_followup_query(question, chat_history)
    includes_live_time = has_time_request(question)
    cache_eligible = not is_followup and not includes_live_time and not leave_summary

    # 1. Check cache first (only for standalone, non-time-dependent queries)
    cache_enabled = True
    try:
        from src.admin.config_service import load_config

        cache_enabled = load_config().performance.cache_enabled
    except (OSError, ValueError):
        pass
    cached_answer = (
        get_cached_answer(cache, question)
        if (cache_enabled and cache_eligible)
        else None
    )
    if cached_answer and not (
        route == "retrieval" and _is_low_confidence_cached_answer(cached_answer)
    ):
        log_step("CACHE_HIT", route=route)
        log_step("VECTOR_SEARCH", latency="0ms", hits=0, source="cache")
        log_step("BM25_SEARCH", latency="0ms", hits=0, source="cache")
        log_step("SEARCH_DONE", latency="0ms", hits=0, source="cache")
        log_step("LLM_RESPONSE", latency="0ms", source="cache")
        return normalize_vms_links_in_text(cached_answer)

    if not cache_eligible:
        log_step("CACHE_BYPASS", route=route, reason="followup_or_live_tool")
    elif cached_answer:
        log_step("CACHE_BYPASS", route=route, reason="low_confidence_answer")
    else:
        log_step("CACHE_MISS", route=route)

    # 2. Handle small talk
    if route == "small_talk":
        answer = active_response_text(
            "greeting_prompt",
            "Hello! How can I assist you today with the VMS platform?",
        )
        if cache_enabled and cache_eligible:
            update_cache(cache, question, answer, route)
        log_step("VECTOR_SEARCH", latency="0ms", hits=0, source="route")
        log_step("BM25_SEARCH", latency="0ms", hits=0, source="route")
        log_step("SEARCH_DONE", latency="0ms", hits=0, source="route")
        log_step("LLM_RESPONSE", latency="0ms", source="route")
        return answer

    # Convert conversation history to LangChain BaseMessage objects
    lc_messages = to_langchain_messages(chat_history)

    # 3. Handle direct context requests
    if route == "direct_context":
        llm_start = time.perf_counter()
        answer = _invoke_with_fallback(
            build_direct_chain,
            llm,
            {"question": question, "chat_history": lc_messages},
        )
        answer = _sanitize_user_response(normalize_vms_links_in_text(answer))
        llm_latency_ms = int((time.perf_counter() - llm_start) * 1000)

        log_step("VECTOR_SEARCH", latency="0ms", hits=0, source="bypass")
        log_step("BM25_SEARCH", latency="0ms", hits=0, source="bypass")
        log_step("SEARCH_DONE", latency="0ms", hits=0, source="bypass")
        log_step("LLM_RESPONSE", latency=f"{llm_latency_ms}ms", route=route)
        if cache_enabled and cache_eligible:
            update_cache(cache, question, answer, route)
        return answer

    # 4. Perform hybrid retrieval (contextualized for follow-ups, split for multi-part queries)
    retriever = ensemble_retriever or create_ensemble_retriever(vector_db, bm25_index)
    search_query = build_contextualized_query(question, chat_history)
    docs = _retrieve_for_query(retriever, search_query)

    if not docs:
        log_step("SEARCH_EMPTY", route=route)
        fallback_text = active_guardrail_text(
            active_response_text(
                "no_answer_prompt",
                "I don't have information about that in the VMS knowledge base. "
                "Please provide more details or rephrase your question.",
            )
        )
        if includes_live_time:
            return f"{call_time_tool()}\n\n{fallback_text}"
        return fallback_text

    # 5. Generate answer using LCEL RAG chain
    if leave_summary:
        docs = [Document(page_content=leave_summary, metadata={"page": "live_leave_api"})] + list(docs)
    llm_start = time.perf_counter()
    answer = _invoke_with_fallback(
        build_rag_chain,
        llm,
        {"docs": docs, "question": question, "chat_history": lc_messages},
    )
    answer = _sanitize_user_response(normalize_vms_links_in_text(answer))
    llm_latency_ms = int((time.perf_counter() - llm_start) * 1000)
    log_step("LLM_RESPONSE", latency=f"{llm_latency_ms}ms")

    # Guard: Never return an empty string to the user
    if not answer:
        log_step("LLM_EMPTY_RESPONSE", route=route)
        answer = (
            "I'm sorry, I was unable to generate a response. "
            "Please try rephrasing your question or provide more details."
        )

    if includes_live_time:
        answer = f"{call_time_tool()}\n\n{answer}"

    if _is_low_confidence_cached_answer(answer):
        log_step("CACHE_SKIP", route=route, reason="low_confidence_answer")
    elif cache_enabled and cache_eligible:
        update_cache(cache, question, answer, route)

    return answer


def chat() -> None:
    """
    Run the CLI chat interface.

    Loads the knowledge base and allows interactive conversation.
    """
    from dotenv import load_dotenv

    load_dotenv()

    vector_db = load_vector_store()
    bm25_index = load_bm25_index(vector_db)
    ensemble = create_ensemble_retriever(vector_db, bm25_index)

    llm = ChatGroq(
        groq_api_key=os.getenv("GROQ_API_KEY"),
        model_name=CHAT_MODEL,
        temperature=LLM_TEMPERATURE_CHAT,
        max_tokens=LLM_MAX_TOKENS,
    )

    from src.storage.cache import load_cache

    cache = load_cache()
    chat_history: list[dict[str, str]] = []

    print("VAPS chatbot is ready. Type 'exit' to quit.")

    while True:
        question = input("\nYou: ").strip()
        if not question:
            continue
        if question.lower() in {"exit", "quit"}:
            print("Bot: Goodbye.")
            break

        try:
            total_start = time.perf_counter()
            log_step("QUERY_START", query=question)
            log_step("USER_MESSAGE", text=question)

            answer = answer_question(
                vector_db=vector_db,
                bm25_index=bm25_index,
                llm=llm,
                cache=cache,
                chat_history=chat_history,
                question=question,
                ensemble_retriever=ensemble,
            )
            chat_history.append({"role": "user", "content": question})
            chat_history.append({"role": "assistant", "content": answer})

            if len(chat_history) > MAX_HISTORY_MESSAGES:
                chat_history = chat_history[-MAX_HISTORY_MESSAGES:]
            print(f"Bot: {answer}")

            log_step("BOT_MESSAGE", text=answer)

            total_latency_ms = int((time.perf_counter() - total_start) * 1000)
            log_step("TOTAL", latency=f"{total_latency_ms}ms")
        except Exception as exc:
            log_error("CHAT_LOOP_ERROR", exc, question=question)
            print(f"Bot: Request failed: {exc}")
