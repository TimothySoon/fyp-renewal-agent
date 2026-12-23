"""Custom sample replies and planned replies for a case."""
from app import db, workflow
from conftest import case_for, make_policy


def test_custom_sample_replies(api):
    before = api.get("/api/sample-replies").json()
    assert before["custom_total"] == 0 and all(i["custom"] is False for i in before["items"])
    file_text = workflow.SAMPLE_FILE.read_text(encoding="utf-8") if workflow.SAMPLE_FILE.exists() else None

    r = api.post("/api/sample-replies", json={"text": "  Boleh renew, terima kasih.  ",
                                              "expected_intent": "renewal_agreement", "language": "ms"})
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["id"].startswith("SR-") and new["custom"] is True and new["text"] == "Boleh renew, terima kasih."
    after = api.get("/api/sample-replies").json()
    assert after["total"] == before["total"] + 1 and after["custom_total"] == 1
    assert after["items"][-1]["id"] == new["id"] and after["items"][-1]["custom"] is True
    assert {i["id"] for i in after["items"] if not i["custom"]}.isdisjoint({new["id"]})
    assert db.one("SELECT 1 AS ok FROM AuditLog WHERE action='Sample reply added' AND actor_type='Staff'")

    for bad in ({"text": "   "}, {"text": "x", "expected_intent": "maybe"}, {"text": "y" * 2001}):
        assert api.post("/api/sample-replies", json=bad).status_code == 400, bad
    assert api.delete("/api/sample-replies/1").status_code == 400  # built-in/file ids cannot be deleted
    assert api.delete("/api/sample-replies/SR-99999").status_code == 404
    assert api.delete(f"/api/sample-replies/{new['id']}").json() == {"ok": True, "deleted": new["id"]}
    assert api.get("/api/sample-replies").json()["custom_total"] == 0
    # the JSON file is never written
    if file_text is not None:
        assert workflow.SAMPLE_FILE.read_text(encoding="utf-8") == file_text


def test_custom_reply_is_used_by_simulate(api, monkeypatch):
    make_policy(10)
    workflow.run_pipeline()
    api.post("/api/sample-replies", json={"text": "Tak nak renew, panel dah buang."})
    monkeypatch.setattr(workflow, "load_sample_replies", lambda: ([], "test"))
    item = api.post("/api/demo/simulate-replies", json={"count": 1}).json()["items"][0]
    assert item["custom"] is True and item["intent"] == "renewal_decline"


def test_planned_reply_used_first_then_cleared(api):
    pids = [make_policy(d) for d in (10, 11, 12, 13, 14)]
    workflow.run_pipeline()
    planned = case_for(pids[3])["id"]
    r = api.put(f"/api/cases/{planned}/planned-reply", json={"text": "Tak nak renew lah, rumah dah jual."})
    assert r.status_code == 200 and r.json()["planned_reply"] == "Tak nak renew lah, rumah dah jual."
    assert r.json()["case"]["planned_reply"] == r.json()["planned_reply"]
    assert db.one("SELECT 1 AS ok FROM AuditLog WHERE case_id=? AND action='Planned reply saved'", (planned,))

    sim = api.post("/api/demo/simulate-replies", json={"count": 1}).json()
    item = sim["items"][0]
    assert item["case_id"] == planned and item["planned"] is True and item["reply_id"] is None
    assert item["text"] == "Tak nak renew lah, rumah dah jual." and item["intent"] == "renewal_decline"
    detail = api.get(f"/api/cases/{planned}").json()
    assert detail["planned_reply"] is None and detail["can_plan_reply"] is False
    # closed now: planning is refused
    assert api.put(f"/api/cases/{planned}/planned-reply", json={"text": "Yes"}).status_code == 400
    assert api.delete(f"/api/cases/{planned}/planned-reply").status_code == 400


def test_planned_reply_delete_and_errors(api):
    pid = make_policy(10)
    workflow.run_pipeline()
    case_id = case_for(pid)["id"]
    assert api.put(f"/api/cases/{case_id}/planned-reply", json={"text": "  "}).status_code == 400
    assert api.put("/api/cases/RC-99999/planned-reply", json={"text": "Yes"}).status_code == 404
    api.put(f"/api/cases/{case_id}/planned-reply", json={"text": "Yes please renew, thank you."})
    r = api.delete(f"/api/cases/{case_id}/planned-reply")
    assert r.status_code == 200 and r.json()["planned_reply"] is None
    # a manual reply also uses up a planned one
    api.put(f"/api/cases/{case_id}/planned-reply", json={"text": "Yes please renew, thank you."})
    api.post(f"/api/cases/{case_id}/reply", json={"text": "Please change my address to Klang."})
    assert db.one("SELECT planned_reply FROM RenewalCase WHERE id=?", (case_id,))["planned_reply"] is None


def test_reset_wipes_custom_and_planned(api, monkeypatch):
    pid = make_policy(10)
    workflow.run_pipeline()
    api.put(f"/api/cases/{case_for(pid)['id']}/planned-reply", json={"text": "ok"})
    api.post("/api/sample-replies", json={"text": "custom one"})
    monkeypatch.setattr("app.importer.run_import", lambda: {"ok": True})
    assert api.post("/api/demo/reset").status_code == 200
    assert db.one("SELECT COUNT(*) AS n FROM SampleReply")["n"] == 0
    assert db.one("SELECT COUNT(*) AS n FROM RenewalCase WHERE planned_reply IS NOT NULL")["n"] == 0
