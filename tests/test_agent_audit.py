"""Audit test suite for agent intelligence, RAG pipeline, caching, and API."""

from unittest.mock import MagicMock

from fastapi.testclient import TestClient
from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from src.api import admin as admin_api
from src.api import app as api_app
from src.core.prompts import (
    SYSTEM_RAG_INSTRUCTIONS,
    build_contextualized_query,
    classify_query,
    has_time_request,
    is_followup_query,
    split_subquestions,
)
from src.core.rag import (
    _is_low_confidence_cached_answer,
    _sanitize_user_response,
    answer_question,
)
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


def test_live_personal_guard_and_response_hygiene():
    assert classify_query("Show my pending tasks") == "live_personal"
    assert classify_query("How many tasks are open today?") == "live_personal"
    assert classify_query("Why can't I apply for Privilege Leave? What are the eligibility and mandatory fields?") == "retrieval"

    ans = answer_question(
        vector_db=MagicMock(),
        bm25_index=MagicMock(),
        llm=_fake_llm(reply="SHOULD_NOT_CALL_LLM"),
        cache={},
        chat_history=[],
        question="Show my pending tasks",
        ensemble_retriever=_fake_retriever([]),
    )
    assert "Viva Questions" not in ans
    assert "Complaints Task List" in ans
    assert "SHOULD_NOT_CALL_LLM" not in ans

    sanitized = _sanitize_user_response(
        "Use PC_IndentController (path not listed, but controller exists) to submit."
    )
    assert "PC_IndentController" not in sanitized
    assert "path not listed" not in sanitized
    assert "NEVER guess or infer" in SYSTEM_RAG_INSTRUCTIONS


def test_expanded_vms_routes_clickable():
    for path in (
        "/ISM_TaskCreation/:pageId",
        "/ISM_DailyReportGeneration/:pageId",
        "/NocCreation/:pageId",
        "/ChcekClearenceDate/:pageId",
        "/Vapstech_AIConversation/:pageId",
    ):
        linked = normalize_vms_links_in_text(path)
        assert "https://vms.vapstech.com/#/app/" in linked
        assert ":pageId" not in linked


def test_live_leave_integration_all_types(monkeypatch):
    from src.core import leave as leave_mod

    sample_api_response = {
        "leaveName": {
            "$values": [
                {"hrmL_Id": 35, "hrmL_LeaveName": "Comp off", "hrmL_LeaveCode": "COMPOFF", "hrmL_WhenToApplyFlg": "After", "hrmL_MaxLeavesApplyPerMonth": 2, "hrmL_NoOfDays": 30.0},
                {"hrmL_Id": 1, "hrmL_LeaveName": "Casual Leave", "hrmL_LeaveCode": "CL", "hrmL_WhenToApplyFlg": "Before", "hrmL_MaxLeavesApplyPerMonth": 2, "hrmL_NoOfDays": 3.0},
                {"hrmL_Id": 2, "hrmL_LeaveName": "Sick Leave", "hrmL_LeaveCode": "SL", "hrmL_WhenToApplyFlg": "After", "hrmL_MaxLeavesApplyPerMonth": 2, "hrmL_NoOfDays": 2.0},
                {"hrmL_Id": 36, "hrmL_LeaveName": "Optional Leave", "hrmL_LeaveCode": "OL", "hrmL_WhenToApplyFlg": "Before", "hrmL_MaxLeavesApplyPerMonth": 1, "hrmL_NoOfDays": 1.0},
                {"hrmL_Id": 69, "hrmL_LeaveName": "Emergency Leave", "hrmL_LeaveCode": "EL", "hrmL_WhenToApplyFlg": "After", "hrmL_MaxLeavesApplyPerMonth": 1, "hrmL_NoOfDays": 2.0},
                {"hrmL_Id": 49, "hrmL_LeaveName": "Privilege Leave", "hrmL_LeaveCode": "PL", "hrmL_WhenToApplyFlg": "Before", "hrmL_MaxLeavesApplyPerMonth": 5, "hrmL_NoOfDays": 10.0},
            ]
        },
        "online_leave": {"$values": [{"hrmdeS_DesignationName": "Dummy Record", "hrmE_DOJ": "1900-01-01T00:00:00"}]},
        "get_leavestatus": {"$values": []},
        "leaverestriction": {"$values": []},
    }

    monkeypatch.setattr(leave_mod, "fetch_online_leave", lambda mi_id, user_id: sample_api_response)
    monkeypatch.setattr("src.core.rag.fetch_online_leave", lambda mi_id, user_id: sample_api_response)

    api_app.app.state.vector_db = MagicMock()
    api_app.app.state.bm25_index = MagicMock()
    api_app.app.state.ensemble_retriever = _fake_retriever([])
    api_app.app.state.llm = _fake_llm()
    api_app.app.state.cache = {}

    client = TestClient(api_app.app)

    cases = [
        ("Show my Comp off details", "Comp off (COMPOFF)"),
        ("Show my Casual Leave details", "Casual Leave (CL)"),
        ("Show my Sick Leave details", "Sick Leave (SL)"),
        ("Show my Optional Leave details", "Optional Leave (OL)"),
        ("Show my Emergency Leave details", "Emergency Leave (EL)"),
        ("Show my Privilege Leave details", "after 1 year of service completion"),
    ]
    for question, expected_text in cases:
        resp = client.post(
            "/api/webhook/chat",
            json={"message": question, "session_id": "leave-sess", "MI_Id": 17, "User_Id": 61162},
        )
        assert resp.status_code == 200
        assert expected_text in resp.json()["answer"]

    # General leave query should return all 6 types
    all_resp = client.post(
        "/api/webhook/chat",
        json={"message": "Show my leave details", "session_id": "leave-sess", "MI_Id": 17, "User_Id": 61162},
    )
    assert all_resp.status_code == 200
    for code in ("COMPOFF", "CL", "SL", "OL", "EL", "PL"):
        assert code in all_resp.json()["answer"]

    total_resp = client.post(
        "/api/webhook/chat",
        json={"message": "What is my total leave?", "session_id": "leave-total", "MI_Id": 17, "User_Id": 61162},
    )
    assert total_resp.status_code == 200
    assert "Total Configured Leave Limit" in total_resp.json()["answer"]
    assert "48 day(s)" in total_resp.json()["answer"]
