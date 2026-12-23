"""Escalation categories, sorting and the extra list filters."""
import pytest

from app import db, workflow
from conftest import case_for, make_policy


# ---------------------------------------------------------------- categories

@pytest.mark.parametrize("text, category", [
    ("Can renew, but please upgrade me to plan 4 because I added more panels.", "change_request"),
    ("How much is the premium if I make a claim for lightning damage?", "client_question"),
    ("ok", "low_confidence"),
])
def test_reply_escalation_category(waiting_case, text, category):
    workflow.receive_reply(waiting_case, text)
    esc = db.one("SELECT * FROM EscalationCase WHERE case_id=?", (waiting_case,))
    assert esc["category"] == category


def test_missing_data_and_no_reply_categories(fresh):
    blocked = make_policy(10, email=None)
    silent = make_policy(10)
    db.set_cfg("max_reminder_count", 1)
    workflow.run_pipeline()
    workflow.advance_clock(6)
    cat = lambda pid: db.one("SELECT category FROM EscalationCase WHERE case_id=?",  # noqa: E731
                             (case_for(pid)["id"],))["category"]
    assert cat(blocked) == "missing_data" and cat(silent) == "no_reply"


def test_category_from_reason():
    assert db.category_for_reason("Missing required field(s): client email") == "missing_data"
    assert db.category_for_reason("No reply after 3 reminders") == "no_reply"
    assert db.category_for_reason("Low confidence (0.6 < 0.75) on 'renewal_agreement'") == "low_confidence"
    assert db.category_for_reason("Client asked to change policy details") == "change_request"
    assert db.category_for_reason("Client asked a question outside the agent's remit") == "client_question"
    assert db.category_for_reason("something else") == db.category_for_reason(None) == "other"


@pytest.fixture
def mixed(api):
    """Open escalations: 1 missing_data, 1 change_request, 1 client_question; 1 waiting case."""
    make_policy(10, email=None, name="No Mail")
    pids = [make_policy(d, name=f"Client {d}") for d in (11, 12, 13)]
    workflow.run_pipeline()
    workflow.receive_reply(case_for(pids[0])["id"], "Please change my address to Klang before you renew.")
    workflow.receive_reply(case_for(pids[1])["id"], "How much is the premium if I make a claim for lightning?")
    return api


def test_escalation_list_categories(mixed):
    body = mixed.get("/api/escalations").json()
    assert body["total"] == 3
    assert body["counts"] == {"missing_data": 1, "change_request": 1, "client_question": 1,
                              "low_confidence": 0, "no_reply": 0, "other": 0}
    assert body["categories"][0] == {"key": "missing_data", "label": "Missing data"}
    assert [c["key"] for c in body["categories"]] == list(db.CATEGORIES)
    assert all(i["category_label"] == db.CATEGORIES[i["category"]] for i in body["items"])
    only = mixed.get("/api/escalations?category=change_request").json()
    assert only["total"] == 1 and only["items"][0]["category"] == "change_request"
    assert only["counts"] == body["counts"]  # counts ignore the category filter
    # counts respect q and status
    assert sum(mixed.get("/api/escalations?q=No Mail").json()["counts"].values()) == 1
    assert sum(mixed.get("/api/escalations?status=Resolved").json()["counts"].values()) == 0
    assert mixed.get("/api/escalations?category=nope").status_code == 400
    attention = mixed.get("/api/overview").json()["needs_attention"]
    assert attention and all({"category", "category_label"} <= set(r) for r in attention)
    detail = mixed.get(f"/api/escalations/{body['items'][0]['id']}").json()
    assert detail["escalation"]["category_label"] and detail["escalations"][0]["category_label"]


# ---------------------------------------------------------------- sorting

def ids(body, key="id"):
    return [i[key] for i in body["items"]]


def test_sort_cases(mixed):
    for field in ("premium", "end_date", "client_name", "status", "badge", "confidence", "reminder_count",
                  "handler", "created_at", "intent", "source_policy_no", "id"):
        asc = mixed.get(f"/api/cases?sort={field}&dir=asc").json()["items"]
        desc = mixed.get(f"/api/cases?sort={field}&dir=desc").json()["items"]
        values = [r[field] for r in asc]
        non_null = [v for v in values if v is not None]
        assert non_null == sorted(non_null), field
        assert len(desc) == len(asc) == 4
    names = ids(mixed.get("/api/cases?sort=client_name&dir=desc").json(), "client_name")
    assert names == sorted(names, reverse=True)
    assert ids(mixed.get("/api/cases").json()) == sorted(ids(mixed.get("/api/cases").json()))


def test_bad_sort_is_400(mixed):
    for url in ("/api/cases?sort=nope", "/api/cases?sort=id;DROP TABLE Policy", "/api/escalations?sort=reason",
                "/api/policies?sort=client_email", "/api/audit?sort=detail", "/api/clients?sort=address",
                "/api/cases?sort=id&dir=sideways", "/api/clients?dir=up"):
        r = mixed.get(url)
        assert r.status_code == 400 and ("sort" in r.json()["detail"] or "dir" in r.json()["detail"]), url
    assert db.one("SELECT COUNT(*) AS n FROM Policy")["n"] == 4


def test_ids_sort_numerically(api):
    for _ in range(11):
        make_policy(100)
    db.x("INSERT INTO Policy(id,client_id,insurer_id,end_date,data_flags) "
         "VALUES('POL-100000','CL-00001','AGIC','2027-01-01','')")
    got = ids(api.get("/api/policies?sort=id&dir=asc&limit=20").json())
    assert got[8:12] == ["POL-00009", "POL-00010", "POL-00011", "POL-100000"]
    assert ids(api.get("/api/policies?sort=id&dir=desc&limit=1").json()) == ["POL-100000"]


def test_sort_escalations_policies_audit_clients(mixed):
    esc = mixed.get("/api/escalations?sort=category&dir=asc").json()
    assert ids(esc, "category") == sorted(ids(esc, "category"))
    for field in ("id", "case_id", "client_name", "created_at", "age", "staff_name", "end_date"):
        assert mixed.get(f"/api/escalations?sort={field}&dir=desc").json()["total"] == 3, field
    pol = mixed.get("/api/policies?sort=end_date&dir=desc").json()
    assert ids(pol, "end_date") == sorted(ids(pol, "end_date"), reverse=True)
    for field in ("source_policy_no", "client_name", "insurer", "plan", "premium", "status"):
        assert mixed.get(f"/api/policies?sort={field}").status_code == 200, field
    audit = mixed.get("/api/audit?sort=id&dir=asc&limit=500").json()
    assert ids(audit) == sorted(ids(audit))
    assert ids(mixed.get("/api/audit").json()) == sorted(ids(mixed.get("/api/audit").json()), reverse=True)
    for field in ("timestamp", "actor_name", "action", "case_id"):
        assert mixed.get(f"/api/audit?sort={field}&dir=desc").status_code == 200, field
    cl = mixed.get("/api/clients?sort=name&dir=desc").json()
    assert ids(cl, "name") == sorted(ids(cl, "name"), reverse=True)


def test_case_filters(mixed):
    assert mixed.get("/api/cases?insurer=AGIC").json()["total"] == 4
    assert mixed.get("/api/cases?insurer=TMI").json()["total"] == 0
    body = mixed.get("/api/cases?intent=special_case_change").json()
    assert body["total"] == 1 and body["counts"]["Escalated"] == 1
    assert mixed.get("/api/cases?intent=none").json()["total"] == 2
    assert mixed.get("/api/cases?intent=maybe").status_code == 400
    assert mixed.get("/api/cases?handler=System").json()["total"] == 1
    assert mixed.get("/api/cases?handler=System&badge=Escalated").json()["total"] == 0
