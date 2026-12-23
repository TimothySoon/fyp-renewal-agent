"""HTTP routes through FastAPI's TestClient: config validation, lists, demo controls."""
import pytest
from fastapi.testclient import TestClient

from app import db, main, workflow
from conftest import make_policy


@pytest.fixture
def client(fresh):
    for days in (3, 10, 20, 30):
        make_policy(days)
    make_policy(12, email=None)
    workflow.run_pipeline()
    return TestClient(main.app)


def test_config_validation(client):
    for bad in ({"max_reminder_count": 9}, {"reminder_interval_days": 2.5}, {"scan_window_days": "x"},
                {"intent_confidence_threshold": 0.2}, {"unknown_key": 1}, {}):
        assert client.post("/api/config", json=bad).status_code == 400, bad
    # one bad value means nothing is saved
    r = client.post("/api/config", json={"max_reminder_count": 4, "reminder_interval_days": 99})
    assert r.status_code == 400 and db.cfg("max_reminder_count") == "3"

    r = client.post("/api/config", json={"intent_confidence_threshold": 0.8, "max_reminder_count": 4})
    assert r.status_code == 200
    assert {c["key"] for c in r.json()["changed"]} == {"intent_confidence_threshold", "max_reminder_count"}
    assert db.cfg("intent_confidence_threshold") == "0.8"
    rows = db.q("SELECT * FROM AuditLog WHERE action='Configuration changed'")
    assert len(rows) == 2 and all(r["actor_type"] == "Staff" and "ST-01" in r["actor_name"] for r in rows)
    item = next(i for i in client.get("/api/config").json()["items"] if i["key"] == "max_reminder_count")
    assert item["value"] == 4 and item["updated_by"] == "ST-01"


def test_lists_are_paginated(client):
    for url in ("/api/cases", "/api/escalations", "/api/audit", "/api/policies", "/api/insurers",
                "/api/sample-replies", "/api/config"):
        body = client.get(url).json()
        assert "items" in body and "total" in body, url
    page = client.get("/api/cases?limit=2&offset=1").json()
    assert len(page["items"]) == 2 and page["total"] == 5
    assert page["counts"]["Pending"] == 4 and page["counts"]["Escalated"] == 1
    assert client.get("/api/cases?badge=Escalated").json()["total"] == 1
    assert client.get("/api/cases?limit=0").status_code == 422


def test_case_reply_and_detail(client):
    case_id = client.get("/api/cases?badge=Pending&limit=1").json()["items"][0]["id"]
    r = client.post(f"/api/cases/{case_id}/reply", json={"text": "Yes, renew please. Thank you."})
    assert r.status_code == 200
    body = r.json()
    assert body["case"]["badge"] == "Renewed"
    assert {"case", "policy", "client", "insurer", "emails", "audit", "escalations"} <= set(body)
    assert client.post(f"/api/cases/{case_id}/reply", json={"text": "again"}).status_code == 400
    assert client.get("/api/cases/RC-99999").status_code == 404


def test_escalation_resolve_flow(client):
    esc = client.get("/api/escalations?status=Open").json()["items"][0]
    detail = client.get(f"/api/escalations/{esc['id']}").json()
    assert "client email" in detail["escalation"]["reason"]
    r = client.post(f"/api/escalations/{esc['id']}/resolve", json={"outcome": "other", "note": "called"})
    assert r.status_code == 200 and r.json()["escalation"]["status"] == "Resolved"
    assert client.get("/api/escalations?status=Resolved").json()["total"] == 1
    assert client.post(f"/api/escalations/{esc['id']}/resolve", json={"outcome": "other"}).status_code == 400
    assert client.post(f"/api/escalations/{esc['id']}/resolve", json={"outcome": "maybe"}).status_code == 400


def test_policies_filters(client):
    body = client.get("/api/policies?status=In renewal").json()
    assert body["total"] == 5 and body["counts"]["In renewal"] == 5
    assert client.get("/api/policies?insurer=TMI").json()["total"] == 0
    assert client.get("/api/policies?flag=nonsense").status_code == 400
    pid = body["items"][0]["id"]
    detail = client.get(f"/api/policies/{pid}").json()
    assert detail["policy"]["id"] == pid and len(detail["cases"]) == 1


def test_simulate_replies(client):
    r = client.post("/api/demo/simulate-replies", json={"count": 3}).json()
    assert r["processed"] == 3 and len(r["items"]) == 3
    assert {"case_id", "text", "intent", "confidence", "status", "badge"} <= set(r["items"][0])
    r = client.post("/api/demo/simulate-replies", json={"count": 5}).json()
    assert r["processed"] == 1 and "Only 1" in r["note"]


def test_new_business_route(client):
    r = client.post("/api/new-business", json={"name": "Tan Wei Liang", "email": "weiliang@client.test",
                                               "insurer_id": "AGIC", "plan": 2, "premium": 242.2,
                                               "state": "Johor"})
    assert r.status_code == 200 and r.json()["case"]["badge"] == "Renewed"
    bad = client.post("/api/new-business", json={"name": "X", "email": "x@client.test", "insurer_id": "AGIC",
                                                 "plan": 12, "premium": 10, "state": "Johor"})
    assert bad.status_code == 400


def test_overview_and_misc(client):
    o = client.get("/api/overview").json()
    assert o["counts"]["Pending"] == 4 and o["totals"]["open_escalations"] == 1
    assert o["llm"]["enabled"] is False and o["staff"]["id"] == "ST-01"
    mermaid = client.get("/api/graph").json()["mermaid"]
    assert "classify" in mermaid and "wait_for_staff" in mermaid
    adv = client.post("/api/clock/advance", json={"days": 3}).json()
    assert adv["sim_offset"] == 3 and adv["totals"]["reminders"] == 4
    assert client.post("/api/clock/advance", json={"days": 0}).status_code == 400
    assert client.get("/").status_code == 200
    assert client.get("/api/does-not-exist").status_code == 404
