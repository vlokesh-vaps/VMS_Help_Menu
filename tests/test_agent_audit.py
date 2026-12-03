"""Audit test suite for agent intelligence, RAG pipeline, caching, and API."""

from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from src.api import admin as admin_api
from src.api import app as api_app
from src.core.prompts import (
    build_contextualized_query,
    classify_query,
    has_time_request,
    is_followup_query,
    split_subquestions,
)
from src.core.rag import _is_low_confidence_cached_answer, answer_question
from src.core.vms_routes import normalize_vms_links_in_text
from src.storage.cache import get_cached_answer


def _fake_llm(capture: list[object] | None = None, reply: str = "Use [Open Create Ticket in VMS](https://vms.vapstech.com/#/app/ISM_CommonTask/1)."):
    def _invoke(prompt_value):
        if capture is not None:
            capture.append(prompt_value)
        return AIMessage(content=reply)

    return RunnableLambda(_invoke)


def _fake_retriever(docs: list[Document], queries: list[str] | None = None):
    def _invoke(query: str):
        if queries is not None:
            queries.append(query)
        return docs

    return RunnableLambda(_invoke)


def test_intent_detection_and_multi_question():
    assert classify_query("Hello!") == "small_talk"
    assert classify_query("Hi, how do I create a ticket in VMS?") == "retrieval"
    assert classify_query("What time is it?") == "tool_call"
    assert classify_query("What time is it and how do I create a ticket?") == "retrieval"
    assert has_time_request("What time is it and how do I create a ticket?") is True
    assert classify_query("A" * 1500 + " how do I create a ticket?") == "retrieval"
    assert classify_query("Base the questions on the following content: ...") == "direct_context"

    parts = split_subquestions("How do I create a ticket? How do I reassign it?")
    assert len(parts) == 2
    assert parts[0].endswith("?")
    assert parts[1].endswith("?")


def test_followup_contextualization_and_cache_bypass():
    history = [
        {"role": "user", "content": "Tell me about Version Task Request Approval."},
        {"role": "assistant", "content": "You can submit version tasks in IVRM_VersionTask_RequestApproval."},
    ]
    assert is_followup_query("How do I approve it?", history) is True
    contextualized = build_contextualized_query("How do I approve it?", history)
    assert "Version Task Request Approval" in contextualized

    queries: list[str] = []
    docs = [Document(page_content="Click Approve on Version Task Request.", metadata={"page": 4})]
    cache = {
        "how do i approve it?": {"answer": "WRONG_UNRELATED_CACHE"},
    }
    answer = answer_question(
        vector_db=MagicMock(),
        bm25_index=MagicMock(),
        llm=_fake_llm(reply="Open Version Task Request Approval and click Approve."),
        cache=cache,
        chat_history=history,
        question="How do I approve it?",
        ensemble_retriever=_fake_retriever(docs, queries),
    )
    assert "WRONG_UNRELATED_CACHE" not in answer
    assert len(queries) == 1
    assert "Version Task Request Approval" in queries[0]


def test_low_confidence_not_cached_and_empty_cache_short_circuit():
    assert _is_low_confidence_cached_answer(
        "I don't have information about that in the official VMS documentation. Please provide more details."
    )
    assert get_cached_answer({}, "How do I create a ticket?") is None


def test_vms_link_normalization_edge_cases():
    assert "[ISM Dashboard](https://vms.vapstech.com/#/app/ISMDashboard/)" in normalize_vms_links_in_text(
        "[ISM Dashboard](/ISMDashboard/)"
    )
    assert "https://vms.vapstech.com/#/app/ISM_CommonTask/1" in normalize_vms_links_in_text(
        "(/ISM_CommonTask/:pageId)"
    )


def test_api_chat_and_admin_auth(monkeypatch):
    api_app.app.state.vector_db = MagicMock()
    api_app.app.state.bm25_index = MagicMock()
    api_app.app.state.ensemble_retriever = _fake_retriever(
        [Document(page_content="Create a ticket in ISM_CommonTask.", metadata={"page": 2})]
    )
    api_app.app.state.llm = _fake_llm()
    api_app.app.state.cache = {}

    client = TestClient(api_app.app)

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    resp = client.post("/api/webhook/chat", json={"message": "How do I create a ticket?", "session_id": "sess-1"})
    assert resp.status_code == 200
    assert "ISM_CommonTask" in resp.json()["answer"]

    # Admin auth checks
    monkeypatch.setattr(admin_api, "ADMIN_USERNAME", "adminuser")
    monkeypatch.setattr(admin_api, "ADMIN_PASSWORD", "secretpass")
    monkeypatch.setattr(admin_api, "ADMIN_TOKEN", "tok123")

    unauth = client.get("/api/admin/config")
    assert unauth.status_code == 401

    auth_resp = client.get("/api/admin/config", auth=("adminuser", "secretpass"))
    assert auth_resp.status_code == 200
    assert "admin_session" in auth_resp.cookies

    token_resp = client.get("/api/admin/config", headers={"x-admin-token": "tok123"})
    assert token_resp.status_code == 200

    logout_resp = client.post("/api/admin/logout", cookies=auth_resp.cookies)
    assert logout_resp.status_code == 200
    assert logout_resp.json() == {"logged_out": True}
