"""Workflow: scan window, required-field guard, every branch after a reply, reminder cap,
human resume (including after a restart), new business and ID safety."""
from datetime import date

import pytest

from app import db, workflow
from conftest import case_for, make_policy


def emails(case_id, direction=None):
    sql = "SELECT * FROM EmailMessage WHERE case_id=?" + (" AND direction=?" if direction else "")
    return db.q(sql, (case_id, direction) if direction else (case_id,))


def actions(case_id):
    return [a["action"] for a in db.q("SELECT action FROM AuditLog WHERE case_id=? ORDER BY id", (case_id,))]


def open_escalation(case_id):
    return db.one("SELECT * FROM EscalationCase WHERE case_id=? AND status='Open'", (case_id,))


# ---------------------------------------------------------------- scan

def test_scan_window_edges(fresh):
    window = int(db.cfg("scan_window_days"))
    assert window == 60
    before = make_policy(-1)
    today = make_policy(0)
    last_day = make_policy(window)
    after = make_policy(window + 1)
    bad = make_policy(10, flags="bad_end_date")
    assert workflow.scan() == 2
    assert case_for(today) and case_for(last_day)
    assert not case_for(before) and not case_for(after) and not case_for(bad)
    assert workflow.scan() == 0  # no duplicate case for a policy with an open case


def test_scan_window_follows_config(fresh):
    make_policy(20)
    db.set_cfg("scan_window_days", 14)
    assert workflow.scan() == 0
    db.set_cfg("scan_window_days", 30)
    assert workflow.scan() == 1


def test_notice_content(waiting_case):
    out = emails(waiting_case, "out")
    assert len(out) == 1
    assert "solar PV" in out[0]["body"] and "RM242.20" in out[0]["body"]
    assert "Outreach email sent" in actions(waiting_case)


# ---------------------------------------------------------------- required-field guard

def test_missing_email_blocks_notice_and_escalates(fresh):
    pid = make_policy(10, email=None)
    result = workflow.run_pipeline()
    assert result["blocked"] == 1 and result["notices"] == 0
    rc = case_for(pid)
    assert rc["status"] == "Escalated"
    esc = open_escalation(rc["id"])
    assert "client email" in esc["reason"]
    assert emails(rc["id"], "out") == []  # nothing went to the client
    assert len(emails(rc["id"], "internal")) == 1


def test_placeholder_policy_number_does_not_block(fresh):
    pid = make_policy(10, policy_no="HOLD", flags="placeholder_policy_no")
    workflow.run_pipeline()
    rc = case_for(pid)
    assert rc["status"] == "Notice Sent"
    assert pid in emails(rc["id"], "out")[0]["subject"]  # our reference is used instead


# ---------------------------------------------------------------- branches after a reply

def test_agree_renews_and_notifies_insurer(waiting_case):
    pid = case_for_policy(waiting_case)
    old_end = db.one("SELECT end_date FROM Policy WHERE id=?", (pid,))["end_date"]
    workflow.receive_reply(waiting_case, "Yes please renew my solar insurance, same plan. Thank you!")
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (waiting_case,))
    assert (rc["status"], rc["outcome"], rc["intent"]) == ("Closed", "renewed", "renewal_agreement")
    assert db.badge_for(rc["status"], rc["outcome"], rc["reminder_count"]) == "Renewed"
    new_end = db.one("SELECT end_date FROM Policy WHERE id=?", (pid,))["end_date"]
    assert (date.fromisoformat(new_end) - date.fromisoformat(old_end)).days in (365, 366)
    assert any(e["recipient"] == "renewals@agic.test" for e in emails(waiting_case, "out"))
    assert "Policy renewal confirmed: insurer notified" in actions(waiting_case)


def test_decline_closes_without_insurer_email(waiting_case):
    pid = case_for_policy(waiting_case)
    old_end = db.one("SELECT end_date FROM Policy WHERE id=?", (pid,))["end_date"]
    workflow.receive_reply(waiting_case, "Tak nak renew lah, rumah dah jual bulan lepas.")
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (waiting_case,))
    assert (rc["status"], rc["outcome"], rc["intent"]) == ("Closed", "declined", "renewal_decline")
    assert db.one("SELECT end_date FROM Policy WHERE id=?", (pid,))["end_date"] == old_end
    assert not any(e["recipient"].endswith("agic.test") for e in emails(waiting_case, "out"))


@pytest.mark.parametrize("text, intent, reason", [
    ("Can renew, but please upgrade me to plan 4 because I added more panels.",
     "special_case_change", "change"),
    ("How much is the premium if I make a claim for lightning damage?",
     "special_case_query", "question"),
    ("ok", "renewal_agreement", "Low confidence"),
    ("Let me think about it and get back to you next week.", "renewal_defer", "more time"),
    ("I am out of office until Monday. This is an automatic reply.", "auto_reply", "Automatic reply"),
])
def test_escalation_branches(waiting_case, text, intent, reason):
    workflow.receive_reply(waiting_case, text)
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (waiting_case,))
    assert rc["status"] == "Escalated" and rc["intent"] == intent
    esc = open_escalation(waiting_case)
    assert reason in esc["reason"]
    assert esc["detail"] == text
    assert esc["assigned_staff_id"] in ("ST-02", "ST-03")
    assert "Escalation case opened" in actions(waiting_case)


@pytest.mark.parametrize("text, intent, category", [
    ("收到。", "renewal_agreement", "low_confidence"),
    ("Boleh.", "renewal_agreement", "low_confidence"),
    ("Tahun depan saya nak tukar syarikat insurans ke TMI.", "renewal_decline", "change_request"),
    ("下一期我想换成TMI保险公司。", "renewal_decline", "change_request"),
])
def test_confident_yes_or_no_still_needs_staff(waiting_case, monkeypatch, text, intent, category):
    monkeypatch.setattr(workflow.llm, "classify", lambda t: {
        "intent": intent, "confidence": 0.95, "reason": "test", "source": "test"})
    workflow.receive_reply(waiting_case, text)
    assert db.one("SELECT status FROM RenewalCase WHERE id=?", (waiting_case,))["status"] == "Escalated"
    assert open_escalation(waiting_case)["category"] == category


@pytest.mark.parametrize("text, intent, outcome", [
    ("Yes please renew", "renewal_agreement", "renewed"),
    ("我确认续保。", "renewal_agreement", "renewed"),
    ("Please renew, no changes.", "renewal_agreement", "renewed"),
    ("今年不续了。", "renewal_decline", "declined"),
])
def test_clear_yes_or_no_is_still_automatic(waiting_case, monkeypatch, text, intent, outcome):
    monkeypatch.setattr(workflow.llm, "classify", lambda t: {
        "intent": intent, "confidence": 0.95, "reason": "test", "source": "test"})
    workflow.receive_reply(waiting_case, text)
    assert db.one("SELECT outcome FROM RenewalCase WHERE id=?", (waiting_case,))["outcome"] == outcome


def test_reply_only_when_waiting(waiting_case):
    workflow.receive_reply(waiting_case, "Tak nak renew, panel dah buang.")
    with pytest.raises(ValueError):
        workflow.receive_reply(waiting_case, "Yes renew")


# ---------------------------------------------------------------- reminder loop

def test_reminder_cap_escalates(waiting_case):
    db.set_cfg("reminder_interval_days", 2)
    db.set_cfg("max_reminder_count", 2)
    workflow.advance_clock(2)
    assert db.one("SELECT reminder_count FROM RenewalCase WHERE id=?", (waiting_case,))["reminder_count"] == 1
    workflow.advance_clock(1)  # not due yet
    assert db.one("SELECT reminder_count FROM RenewalCase WHERE id=?", (waiting_case,))["reminder_count"] == 1
    workflow.advance_clock(1)
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (waiting_case,))
    assert rc["reminder_count"] == 2 and rc["status"] == "Notice Sent"
    assert db.badge_for(rc["status"], rc["outcome"], rc["reminder_count"]) == "Reminded"
    workflow.advance_clock(2)
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (waiting_case,))
    assert rc["status"] == "Escalated"
    assert open_escalation(waiting_case)["reason"] == "No reply after 2 reminders"
    assert len([e for e in emails(waiting_case, "out") if e["subject"].startswith("Reminder")]) == 2


# ---------------------------------------------------------------- human resume

@pytest.fixture
def escalated_case(waiting_case):
    workflow.receive_reply(waiting_case, "Please change my address to Klang before you renew.")
    return waiting_case, open_escalation(waiting_case)["id"]


def test_resume_renewed(escalated_case):
    case_id, esc_id = escalated_case
    pid = case_for_policy(case_id)
    old_end = db.one("SELECT end_date FROM Policy WHERE id=?", (pid,))["end_date"]
    workflow.resume_case(esc_id, "renewed", "ST-01", "Address updated by phone")
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (case_id,))
    assert (rc["status"], rc["outcome"]) == ("Closed", "renewed")
    esc = db.one("SELECT * FROM EscalationCase WHERE id=?", (esc_id,))
    assert (esc["status"], esc["outcome"], esc["note"]) == ("Resolved", "renewed", "Address updated by phone")
    assert db.one("SELECT end_date FROM Policy WHERE id=?", (pid,))["end_date"] > old_end
    assert any(e["recipient"] == "renewals@agic.test" for e in emails(case_id, "out"))
    staff_rows = db.q("SELECT * FROM AuditLog WHERE case_id=? AND actor_type='Staff'", (case_id,))
    assert staff_rows and "ST-01" in staff_rows[0]["actor_name"]


def test_resume_declined(escalated_case):
    case_id, esc_id = escalated_case
    workflow.resume_case(esc_id, "declined", "ST-01")
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (case_id,))
    assert (rc["status"], rc["outcome"]) == ("Closed", "declined")
    assert not any(e["recipient"].endswith("agic.test") for e in emails(case_id, "out"))


def test_resume_other_changes_nothing(escalated_case):
    case_id, esc_id = escalated_case
    pid = case_for_policy(case_id)
    old_end = db.one("SELECT end_date FROM Policy WHERE id=?", (pid,))["end_date"]
    n_out = len(emails(case_id, "out"))
    workflow.resume_case(esc_id, "other", "ST-01", "Handled by phone")
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (case_id,))
    assert (rc["status"], rc["outcome"]) == ("Closed", "other")
    assert db.badge_for(rc["status"], rc["outcome"], rc["reminder_count"]) == "Closed"
    assert db.one("SELECT end_date FROM Policy WHERE id=?", (pid,))["end_date"] == old_end
    assert len(emails(case_id, "out")) == n_out  # no client or insurer email


def test_resume_twice_fails(escalated_case):
    _, esc_id = escalated_case
    workflow.resume_case(esc_id, "other", "ST-01")
    with pytest.raises(ValueError):
        workflow.resume_case(esc_id, "renewed", "ST-01")


def test_pause_survives_restart(escalated_case, monkeypatch):
    """A new checkpointer connection and a newly compiled graph (as after a server restart)."""
    case_id, esc_id = escalated_case
    monkeypatch.setattr(workflow, "GRAPH", workflow.build_graph(workflow.open_saver()))
    assert workflow.GRAPH.get_state({"configurable": {"thread_id": case_id}}).next == ("wait_for_staff",)
    workflow.resume_case(esc_id, "renewed", "ST-01")
    assert db.one("SELECT status FROM RenewalCase WHERE id=?", (case_id,))["status"] == "Closed"


# ---------------------------------------------------------------- new business

def test_new_business(fresh):
    ids = workflow.new_business("Lim Mei Ling", "meiling.lim@client.test", "TMI", 3, 350.4, "Penang")
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (ids["case_id"],))
    assert (rc["kind"], rc["status"], rc["outcome"]) == ("new_business", "Closed", "renewed")
    p = db.one("SELECT * FROM Policy WHERE id=?", (ids["policy_id"],))
    assert (p["origin"], p["plan"], p["premium"], p["insurer_id"]) == ("new_business", 3, 350.4, "TMI")
    assert any(e["recipient"] == "renewals@tmi.test" for e in emails(ids["case_id"], "out"))
    assert "New business: insurer notified" in actions(ids["case_id"])


@pytest.mark.parametrize("kwargs", [
    {"name": ""}, {"email": "not-an-email"}, {"insurer_id": "XYZ"}, {"plan": 10},
    {"premium": 0}, {"state": "Atlantis"},
])
def test_new_business_validation(fresh, kwargs):
    args = {"name": "A", "email": "a@client.test", "insurer_id": "AGIC", "plan": 1,
            "premium": 150.4, "state": "Selangor", **kwargs}
    with pytest.raises(ValueError):
        workflow.new_business(**args)


# ---------------------------------------------------------------- IDs

def test_ids_never_reused_after_delete(fresh):
    make_policy(5)
    make_policy(6)
    workflow.scan()
    last = db.one("SELECT id FROM RenewalCase ORDER BY id DESC")["id"]
    db.x("DELETE FROM RenewalCase WHERE id=?", (last,))
    make_policy(7)
    workflow.scan()
    ids = [r["id"] for r in db.q("SELECT id FROM RenewalCase ORDER BY id")]
    # the deleted case's policy is rescanned, plus the new policy: 3 cases, none reusing `last`
    assert len(ids) == len(set(ids)) == 3
    assert last not in ids


def case_for_policy(case_id):
    return db.one("SELECT policy_id FROM RenewalCase WHERE id=?", (case_id,))["policy_id"]
