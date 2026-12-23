"""Staff edits and adds: clients, policies, flag recompute, audit rows, all-or-nothing."""
from datetime import timedelta

from app import db, workflow
from conftest import case_for, make_policy


def client_of(pid):
    return db.one("SELECT client_id FROM Policy WHERE id=?", (pid,))["client_id"]


def staff_audits(action):
    return db.q("SELECT * FROM AuditLog WHERE action=? AND actor_type='Staff' ORDER BY id", (action,))


# ---------------------------------------------------------------- clients

def test_edit_client_writes_audit(api):
    cid = client_of(make_policy(100, name="Old Name"))
    r = api.patch(f"/api/clients/{cid}", json={"name": "New Name", "phone": "019-111 2222", "state": "Johor"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert {c["field"] for c in body["changed"]} == {"name", "phone", "state"}
    assert body["client"]["name"] == "New Name" and len(body["policies"]) == 1
    row = staff_audits("Client updated")[-1]
    assert "ST-01" in row["actor_name"] and cid in row["detail"]
    assert "name: Old Name -> New Name" in row["detail"]
    # no change: no audit row
    again = api.patch(f"/api/clients/{cid}", json={"name": "New Name"}).json()
    assert again["changed"] == [] and len(staff_audits("Client updated")) == 1


def test_edit_client_validation_is_all_or_nothing(api):
    cid = client_of(make_policy(100, name="Keep Me"))
    for bad in ({"name": "X", "email": "not-an-email"}, {"name": ""}, {"state": "Atlantis"},
                {"id": "CL-1"}, {}, {"phone": "1" * 50}):
        r = api.patch(f"/api/clients/{cid}", json=bad)
        assert r.status_code == 400 and r.json()["detail"], bad
    assert db.one("SELECT name FROM Client WHERE id=?", (cid,))["name"] == "Keep Me"
    assert staff_audits("Client updated") == []
    assert api.patch("/api/clients/CL-99999", json={"name": "A"}).status_code == 404


def test_clear_and_set_email(api):
    cid = client_of(make_policy(100))
    assert api.patch(f"/api/clients/{cid}", json={"email": ""}).status_code == 200
    assert db.one("SELECT email FROM Client WHERE id=?", (cid,))["email"] is None
    api.patch(f"/api/clients/{cid}", json={"email": "  New.Mail@Client.Test "})
    assert db.one("SELECT email FROM Client WHERE id=?", (cid,))["email"] == "new.mail@client.test"


def test_fixing_missing_email_keeps_escalation_open(api):
    pid = make_policy(10, email=None)
    workflow.run_pipeline()
    rc = case_for(pid)
    cid = client_of(pid)
    r = api.patch(f"/api/clients/{cid}", json={"email": "found@client.test"}).json()
    assert len(r["open_escalations"]) == 1
    esc = r["open_escalations"][0]
    assert esc["status"] == "Open" and esc["category"] == "missing_data"
    assert db.one("SELECT status FROM RenewalCase WHERE id=?", (rc["id"],))["status"] == "Escalated"
    # staff resolve it by hand; the confirmation now goes to the new address
    done = api.post(f"/api/escalations/{esc['id']}/resolve", json={"outcome": "renewed", "note": "fixed email"})
    assert done.status_code == 200
    assert db.one("SELECT 1 AS ok FROM EmailMessage WHERE case_id=? AND recipient='found@client.test'",
                  (rc["id"],))


def test_list_and_get_clients(api):
    make_policy(100, name="Tan Wei Liang")
    make_policy(100, name="Siti Aminah")
    body = api.get("/api/clients?q=siti").json()
    assert body["total"] == 1 and body["items"][0]["name"] == "Siti Aminah"
    assert body["items"][0]["policy_count"] == 1
    assert api.get("/api/clients?limit=1").json()["total"] == 2
    cid = body["items"][0]["id"]
    detail = api.get(f"/api/clients/{cid}").json()
    assert detail["client"]["id"] == cid and detail["policies"][0]["status"] == "Active"
    assert api.get("/api/clients/CL-99999").status_code == 404


# ---------------------------------------------------------------- policies

def test_real_policy_number_clears_placeholder_flag(api):
    pid = make_policy(100, policy_no="HOLD", flags="placeholder_policy_no")
    r = api.patch(f"/api/policies/{pid}", json={"source_policy_no": "GAS-G0123456-WB-AGY-25"})
    assert r.status_code == 200, r.text
    assert r.json()["policy"]["flags"] == []
    detail = staff_audits("Policy updated")[-1]["detail"]
    assert "source_policy_no: HOLD -> GAS-G0123456-WB-AGY-25" in detail
    assert "data_flags: placeholder_policy_no -> (blank)" in detail


def test_fixing_bad_end_date_lets_scan_pick_it_up(api):
    pid = make_policy(10)
    start = db.one("SELECT start_date FROM Policy WHERE id=?", (pid,))["start_date"]
    db.x("UPDATE Policy SET end_date='2206-05-01', data_flags='bad_end_date' WHERE id=?", (pid,))
    assert workflow.scan() == 0
    good_end = (db.today() + timedelta(days=10)).isoformat()
    r = api.patch(f"/api/policies/{pid}", json={"end_date": good_end}).json()
    assert r["policy"]["flags"] == [] and r["policy"]["status"] == "Expiring"
    assert r["policy"]["period_text"].endswith(good_end[8:10] + "/" + good_end[5:7] + "/" + good_end[:4])
    assert start < good_end
    assert workflow.scan() == 1 and case_for(pid)


def test_flags_follow_edits(api):
    pid = make_policy(100)
    r = api.patch(f"/api/policies/{pid}", json={"plan": None, "premium": "", "state": None}).json()
    assert set(r["policy"]["flags"]) == {"missing_plan", "missing_premium", "missing_state"}
    r = api.patch(f"/api/policies/{pid}", json={"plan": "4", "premium": 300.456, "state": "Perak"}).json()
    assert r["policy"]["flags"] == [] and r["policy"]["plan"] == 4 and r["policy"]["premium"] == 300.46


def test_duplicate_flag_on_both_policies(api):
    a = make_policy(100, policy_no="GAS-G0000001-WB-AGY-25")
    b = make_policy(100, policy_no="GAS-G0000002-WB-AGY-25")
    api.patch(f"/api/policies/{b}", json={"source_policy_no": "GAS-G0000001-WB-AGY-25"})
    flags = lambda pid: db.flags(db.one("SELECT data_flags FROM Policy WHERE id=?", (pid,))["data_flags"])  # noqa: E731
    assert flags(a) == ["duplicate_policy_no"] and flags(b) == ["duplicate_policy_no"]
    api.patch(f"/api/policies/{b}", json={"source_policy_no": "GAS-G0000003-WB-AGY-25"})
    assert flags(a) == [] and flags(b) == []


def test_policy_validation_is_all_or_nothing(api):
    pid = make_policy(100)
    before = db.one("SELECT * FROM Policy WHERE id=?", (pid,))
    for bad in ({"plan": 10}, {"plan": 2.5}, {"plan": True}, {"premium": 0}, {"premium": "abc"},
                {"insurer_id": "XYZ"}, {"end_date": "2026-02-30"}, {"end_date": "01/06/2026"},
                {"end_date": None}, {"start_date": "2030-01-01"}, {"state": "Mars"},
                {"plan": 3, "end_date": before["start_date"]}, {"client_id": "CL-00001"},
                {"capacity_kwp": -1}, {}):
        r = api.patch(f"/api/policies/{pid}", json=bad)
        assert r.status_code == 400 and r.json()["detail"], bad
    assert db.one("SELECT * FROM Policy WHERE id=?", (pid,)) == before
    assert staff_audits("Policy updated") == []
    assert api.patch("/api/policies/POL-99999", json={"plan": 1}).status_code == 404


def test_add_policy_for_existing_client(api):
    cid = client_of(make_policy(100))
    end = (db.today() + timedelta(days=20)).isoformat()
    start = (db.today() + timedelta(days=20 - 364)).isoformat()
    r = api.post("/api/policies", json={"client_id": cid, "insurer_id": "TMI", "plan": 3, "premium": 350,
                                        "start_date": start, "end_date": end, "state": "Penang",
                                        "source_policy_no": "25AKG0009999-00", "capacity_kwp": 6.5})
    assert r.status_code == 200, r.text
    body = r.json()
    pid = body["policy_id"]
    assert body["policy"]["origin"] == "manual" and body["policy"]["flags"] == []
    assert body["cases"] == [] and db.one("SELECT COUNT(*) AS n FROM EmailMessage")["n"] == 0
    added = staff_audits("Policy added")[-1]
    assert added["policy_id"] == pid and "plan: (blank) -> 3" in added["detail"]
    workflow.run_pipeline()  # the normal scan picks it up
    assert case_for(pid)["status"] == "Notice Sent"


def test_add_policy_validation(api):
    cid = client_of(make_policy(100))
    ok = {"client_id": cid, "insurer_id": "AGIC", "start_date": "2026-01-01", "end_date": "2026-12-31"}
    for bad in ({**ok, "client_id": "CL-99999"}, {k: v for k, v in ok.items() if k != "end_date"},
                {k: v for k, v in ok.items() if k != "client_id"}, {**ok, "end_date": "2025-12-31"},
                {**ok, "plan": 0}, {**ok, "colour": "red"}):
        r = api.post("/api/policies", json=bad)
        assert r.status_code == 400 and r.json()["detail"], bad
    assert db.one("SELECT COUNT(*) AS n FROM Policy")["n"] == 1
    # missing optional fields are allowed and flagged like the import does
    flags = api.post("/api/policies", json=ok).json()["policy"]["flags"]
    assert set(flags) == {"placeholder_policy_no", "missing_plan", "missing_state", "missing_premium"}
