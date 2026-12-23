"""Gmail integration with a fake Gmail service (no network): the outbound seam, the sandbox
guard, the live-case and send caps, threading, inbox polling and the status routes."""
import base64
from datetime import timedelta
from email import message_from_bytes, policy

import pytest
from fastapi.testclient import TestClient
from google.auth.exceptions import RefreshError

from app import db, mailer, main, workflow
from conftest import case_for, make_policy
from fake_gmail import FakeGmail

ACCOUNT = "renewals.demo@gmail.com"


def raw_message(body):
    """Decode what the app handed to the Gmail API (the real MIME bytes)."""
    raw = body["raw"]
    return message_from_bytes(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)), policy=policy.default)


def emails(case_id, direction=None):
    sql = "SELECT * FROM EmailMessage WHERE case_id=?" + (" AND direction=?" if direction else "") + " ORDER BY id"
    return db.q(sql, (case_id, direction) if direction else (case_id,))


def audits(action):
    return db.q("SELECT * FROM AuditLog WHERE action=? ORDER BY id", (action,))


def one_live_case():
    pid = make_policy(10)
    workflow.run_pipeline()
    return case_for(pid)["id"]


# ---------------------------------------------------------------- mock mode

def test_mock_mode_is_unchanged(fresh):
    pids = [make_policy(d) for d in (5, 10)]
    workflow.run_pipeline()
    assert mailer.mode() == "mock" and not mailer.working()
    for pid in pids:
        rc = case_for(pid)
        assert rc["email_channel"] == "mock"
        (row,) = emails(rc["id"])
        assert row["channel"] == "mock" and row["gmail_message_id"] is None and row["delivered_to"] is None
        assert row["intended_recipient"] == row["recipient"]
    assert audits("Gmail not used: email kept as mock") == []
    api = TestClient(main.app)
    status = api.get("/api/gmail/status").json()
    assert status["mode"] == "mock" and status["working"] is False and status["state"] == "off"
    assert api.post("/api/gmail/poll").status_code == 400


# ---------------------------------------------------------------- outbound

def test_to_is_always_the_sandbox_plus_address(gmail):
    case_id = one_live_case()
    client_email = db.case_context(case_id)["client_email"]
    (body,) = gmail.sent_bodies
    msg = raw_message(body)
    plus = f"renewals.demo+{case_id.lower()}@gmail.com"
    assert msg["To"] == plus and msg["Reply-To"] == plus
    assert msg["Cc"] is None and msg["Bcc"] is None
    assert client_email not in str(msg["To"]) + str(msg["Reply-To"])
    assert msg["Subject"].startswith(f"[{case_id}] Renewal notice")
    text = msg.get_content()
    assert text.startswith(f"[SANDBOX] Intended for: {client_email} (client)\n\nDear ")
    (row,) = emails(case_id)
    assert row["channel"] == "gmail" and row["recipient"] == client_email
    assert row["intended_recipient"] == client_email and row["delivered_to"] == plus
    assert row["gmail_message_id"] and row["gmail_thread_id"]
    assert case_for(db.case_context(case_id)["policy_id"])["email_channel"] == "gmail"


def test_sandbox_override_and_hard_check(gmail, monkeypatch):
    monkeypatch.setenv("GMAIL_SANDBOX_TO", "Other.Box+x@Example.com")
    case_id = one_live_case()
    assert raw_message(gmail.sent_bodies[0])["To"] == f"other.box+{case_id.lower()}@example.com"

    # if the address ever came out wrong, nothing is sent and the email stays mock
    monkeypatch.setattr(mailer, "plus_address", lambda cid: "victim@client.test")
    pid = make_policy(12)
    workflow.run_pipeline()
    rc = case_for(pid)
    assert len(gmail.sent_bodies) == 1
    assert rc["email_channel"] == "mock" and emails(rc["id"])[0]["channel"] == "mock"
    assert "Sandbox check failed" in audits("Gmail not used: email kept as mock")[0]["detail"]


def test_live_case_cap(gmail):
    db.set_cfg("gmail_daily_live_cases", 2)
    pids = [make_policy(d) for d in (30, 5, 20, 10)]
    workflow.run_pipeline()
    channels = {pid: case_for(pid)["email_channel"] for pid in pids}
    assert sorted(channels.values()) == ["gmail", "gmail", "mock", "mock"]
    # earliest end date first: the policies ending in 5 and 10 days go live
    assert channels[pids[1]] == channels[pids[3]] == "gmail"
    assert len(gmail.sent_bodies) == 2
    assert mailer.status()["live_cases_today"] == 2
    # the cap is also reached for later runs today
    make_policy(3)
    workflow.run_pipeline()
    assert len(gmail.sent_bodies) == 2
    assert audits("Gmail not used: email kept as mock") == []  # the cap is normal, not a fallback


def test_follow_ups_use_gmail_and_keep_the_thread(gmail):
    db.set_cfg("gmail_daily_live_cases", 1)
    mock_pid = make_policy(20)
    case_id = one_live_case()   # ends sooner, so it is the one live case
    notice = gmail.store[emails(case_id)[0]["gmail_message_id"]]
    workflow.advance_clock(3)   # reminder 1; the poll before it skips our own notice
    assert len(gmail.sent_bodies) == 2
    reminder = gmail.sent_bodies[1]
    assert reminder["threadId"] == notice["threadId"]
    notice_id = next(h["value"] for h in notice["payload"]["headers"] if h["name"] == "Message-ID")
    assert raw_message(reminder)["In-Reply-To"] == notice_id
    assert raw_message(reminder)["Subject"].startswith(f"[{case_id}] Reminder 1")

    # an escalation email to staff also goes via Gmail, to the sandbox, in the same thread
    gmail.reply(case_id, "Can renew, but please upgrade me to plan 4 because I added more panels.")
    result = mailer.poll_inbox()
    assert result["classified"] == 1 and result["items"][0]["status"] == "Escalated"
    staff_mail = raw_message(gmail.sent_bodies[-1])
    assert staff_mail["To"] == f"renewals.demo+{case_id.lower()}@gmail.com"
    assert staff_mail.get_content().startswith("[SANDBOX] Intended for: ") and "(staff)" in staff_mail.get_content()
    assert gmail.sent_bodies[-1]["threadId"] == notice["threadId"]
    assert all(e["channel"] == "gmail" for e in emails(case_id))
    # a mock case's follow-ups (its reminder) stay mock
    mock_case = case_for(mock_pid)
    assert mock_case["email_channel"] == "mock" and mock_case["reminder_count"] == 1
    assert [e["channel"] for e in emails(mock_case["id"])] == ["mock", "mock"]


def test_hard_send_limit_falls_back_to_mock(gmail, monkeypatch):
    monkeypatch.setenv("GMAIL_MAX_SENDS_PER_DAY", "1")
    pids = [make_policy(d) for d in (5, 10, 15)]
    workflow.run_pipeline()
    assert len(gmail.sent_bodies) == 1
    assert [case_for(p)["email_channel"] for p in pids] == ["gmail", "mock", "mock"]
    notes = audits("Gmail not used: email kept as mock")
    assert len(notes) == 1 and "send limit" in notes[0]["detail"]
    status = mailer.status()
    assert status["sends_today"] == 1 and status["sends_cap"] == 1


def test_missing_token_falls_back_cleanly(fresh, monkeypatch, tmp_path):
    monkeypatch.setenv("EMAIL_MODE", "gmail")
    monkeypatch.setenv("GMAIL_TOKEN_FILE", str(tmp_path / "missing.json"))
    try:
        assert mailer.connect() is False   # what the app does at start; never raises
        api = TestClient(main.app)
        status = api.get("/api/gmail/status").json()
        assert status["mode"] == "gmail" and status["working"] is False
        assert status["state"] == "not_configured" and "gmail_auth" in status["error"]
        assert api.get("/api/overview").json()["email"]["working"] is False
        pids = [make_policy(d) for d in (5, 10, 15)]
        run = workflow.run_pipeline()
        assert run["notices"] == 3 and run["email"]["gmail_sent"] == 0
        assert all(case_for(p)["email_channel"] == "mock" for p in pids)
        assert len(audits("Gmail not used: email kept as mock")) == 1   # one note per run
        poll = api.post("/api/gmail/poll")
        assert poll.status_code == 400 and "not working" in poll.json()["detail"]
    finally:
        monkeypatch.setenv("EMAIL_MODE", "mock")
        mailer.connect()


def test_refresh_failure_sets_needs_reauth(gmail):
    gmail.fail = RefreshError("invalid_grant: Token has been expired or revoked.")
    pid = make_policy(10)
    run = workflow.run_pipeline()   # the poll fails, then the notice falls back to mock
    assert run["notices"] == 1 and run["email"]["poll"]["errors"] == 1
    status = mailer.status()
    assert status["state"] == "needs_reauth" and status["working"] is False
    assert "gmail_auth" in status["error"]
    assert case_for(pid)["email_channel"] == "mock"
    assert len(audits("Gmail not used: email kept as mock")) == 1
    # the same at start-up
    assert mailer.connect() is False and mailer.status()["state"] == "needs_reauth"


def test_no_internet_gives_a_plain_message_and_falls_back(gmail):
    from google.auth.exceptions import TransportError
    try:
        raise OSError("Failed to resolve 'oauth2.googleapis.com'")
    except OSError as cause:
        err = TransportError("HTTPSConnectionPool(host='oauth2.googleapis.com', port=443): Max retries")
        err.__cause__ = cause
    gmail.fail = err
    assert mailer.is_network_error(err)
    pid = make_policy(10)
    run = workflow.run_pipeline()   # the pipeline never stops because of Gmail
    assert run["notices"] == 1 and case_for(pid)["email_channel"] == "mock"
    assert "Cannot reach Google" in run["email"]["poll"]["error"]
    assert "HTTPSConnectionPool" not in run["email"]["poll"]["error"]
    assert mailer.status()["state"] != "needs_reauth"   # no sign-in needed: only the network failed
    assert mailer.connect() is False and "Cannot reach Google" in mailer.status()["error"]
    assert not mailer.is_network_error(ValueError("bad"))


# ---------------------------------------------------------------- inbound

def test_reply_matched_by_thread_is_classified_and_routed(gmail):
    case_id = one_live_case()
    gid = gmail.reply(case_id, "Yes please renew my solar insurance, same plan. Thank you!",
                      subject="Re: hello")   # no tag: only the thread can match it
    result = mailer.poll_inbox()
    assert result["checked"] == 1 and result["matched"] == 1 and result["classified"] == 1
    (item,) = result["items"]
    assert item == {"gmail_id": gid, "case_id": case_id, "result": "classified", "matched_by": "thread",
                    "intent": "renewal_agreement", "status": "Closed"}
    (inbound,) = emails(case_id, "in")
    assert inbound["gmail_message_id"] == gid and inbound["channel"] == "gmail"
    assert inbound["body"] == "Yes please renew my solar insurance, same plan. Thank you!"
    # the confirmation and the insurer notification went to the sandbox in the same thread
    roles = [raw_message(b).get_content().split("\n")[0] for b in gmail.sent_bodies[1:]]
    assert roles[0].endswith("(client)") and roles[1].endswith("renewals@agic.test (insurer)")
    assert "threadId" not in gmail.sent_bodies[0]   # the notice starts the thread
    assert {b["threadId"] for b in gmail.sent_bodies[1:]} == {gmail.store[gid]["threadId"]}


def test_reply_matched_by_subject_tag(gmail):
    case_id = one_live_case()
    gmail.reply(case_id, "Tak nak renew lah, rumah dah jual bulan lepas.", same_thread=False, quote=False)
    (item,) = mailer.poll_inbox()["items"]
    assert item["matched_by"] == "subject" and item["intent"] == "renewal_decline"
    assert db.one("SELECT status FROM RenewalCase WHERE id=?", (case_id,))["status"] == "Closed"


def test_quoted_text_is_stripped():
    english = ("Yes, renew please.\n\nOn Wed, 18 Nov 2026 at 10:00, Renewals <a@gmail.com>\nwrote:\n"
               "> Tak nak renew\n> old text")
    assert mailer.strip_quoted(english) == "Yes, renew please."
    malay = "Ok boleh, sila teruskan.\r\nPada Rab, 18 Nov 2026 10:00, Renewals <a@gmail.com> menulis:\r\n> lama"
    assert mailer.strip_quoted(malay) == "Ok boleh, sila teruskan."
    assert mailer.strip_quoted("> quoted\nmine\n> more") == "mine"
    assert len(mailer.strip_quoted("x" * 5000)) == 4000
    html_only = {"mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(
        b"<div>Yes &amp; renew<br>thanks</div><blockquote>Tak nak renew</blockquote>").decode()}}
    assert mailer.message_text(html_only) == "Yes & renew\nthanks"


def test_quoted_history_does_not_change_the_intent(gmail):
    case_id = one_live_case()
    gmail.reply(case_id, "Yes please renew, same plan as last year. Thank you!")   # quote says "Tak nak renew"
    (item,) = mailer.poll_inbox()["items"]
    assert item["intent"] == "renewal_agreement"
    assert "Tak nak" not in emails(case_id, "in")[0]["body"]


def test_own_mail_is_skipped_but_a_reply_from_the_same_account_is_processed(gmail):
    case_id = one_live_case()
    # our notice is in the inbox (sent to our own plus address) but is never read as a reply
    assert mailer.poll_inbox()["checked"] == 0
    gid = gmail.reply(case_id, "Yes please renew, same plan. Thank you!", sender=ACCOUNT)
    assert gmail.store[gid]["payload"]["headers"][0]["value"] == ACCOUNT   # From = the sandbox account
    result = mailer.poll_inbox()
    assert result["classified"] == 1 and result["items"][0]["gmail_id"] == gid
    # an app mail that is not in the database any more (for example after a reset) is skipped too
    gmail.deliver(f"[{case_id}] Renewal notice", text="old", headers={"X-Renewal-Prototype": case_id})
    result = mailer.poll_inbox()
    assert result["items"][0]["result"] == "own" and result["matched"] == 0


def test_second_poll_does_not_reprocess(gmail):
    case_id = one_live_case()
    gmail.reply(case_id, "Yes please renew, same plan. Thank you!")
    assert mailer.poll_inbox()["classified"] == 1
    again = mailer.poll_inbox()
    assert again["checked"] == 0 and again["items"] == []
    assert len(emails(case_id, "in")) == 1
    assert mailer.status()["last_poll_summary"]["checked"] == 0


def test_reply_to_a_closed_case_is_logged_not_classified(gmail):
    case_id = one_live_case()
    gmail.reply(case_id, "Yes please renew, same plan. Thank you!")
    mailer.poll_inbox()
    sent_before = len(gmail.sent_bodies)
    gid = gmail.reply(case_id, "Actually, can I change my address?")
    (item,) = mailer.poll_inbox()["items"]
    assert item["result"] == "not_waiting" and item["status"] == "Closed"
    assert db.one("SELECT intent FROM RenewalCase WHERE id=?", (case_id,))["intent"] == "renewal_agreement"
    assert emails(case_id, "in")[-1]["gmail_message_id"] == gid
    (note,) = audits("Reply received, case not waiting for a reply")
    assert note["case_id"] == case_id
    assert len(gmail.sent_bodies) == sent_before   # nothing new was sent


def test_unmatched_email_is_reported_once(gmail):
    one_live_case()
    gmail.deliver("Your Google account", text="secret body text", sender="Google <no-reply@accounts.google.com>")
    gmail.deliver("Question [RC-99999]", text="hi", sender="someone@example.com")
    result = mailer.poll_inbox()
    assert result["unmatched"] == 2 and result["matched"] == 0
    rows = audits("Unmatched inbound email")
    assert len(rows) == 2 and "no-reply@accounts.google.com" in rows[0]["detail"]
    assert "Your Google account" in rows[0]["detail"] and "secret body text" not in rows[0]["detail"]
    assert mailer.poll_inbox()["unmatched"] == 0
    assert len(audits("Unmatched inbound email")) == 2


def test_old_mail_after_a_demo_reset_is_not_matched_to_a_new_case(gmail):
    case_id = one_live_case()
    gmail.reply(case_id, "Yes please renew, same plan. Thank you!", quote=False)
    workflow.clear_checkpoints()
    db.wipe()            # what Reset demo data does (GmailSeen is kept)
    db.seed_base()
    pid = make_policy(10)
    db.set_cfg("gmail_daily_live_cases", 0)   # the new RC-00001 stays mock
    workflow.run_pipeline()
    assert case_for(pid)["id"] == case_id
    # the old reply is in a thread the app sent in before the reset: never matched by subject
    assert db.one("SELECT status FROM RenewalCase WHERE id=?", (case_id,))["status"] == "Notice Sent"
    assert len(audits("Unmatched inbound email")) == 1


# ---------------------------------------------------------------- routes, config, poller

def test_routes_and_fields(gmail):
    api = TestClient(main.app)
    db.set_cfg("gmail_daily_live_cases", 1)
    for d in (5, 10):
        make_policy(d)
    run = api.post("/api/pipeline/run").json()
    assert run["email"]["gmail_sent"] == 1 and run["email"]["poll"]["checked"] == 0
    status = api.get("/api/gmail/status").json()
    assert {"mode", "working", "account", "sandbox_to", "error", "live_cases_today", "live_cases_cap",
            "sends_today", "sends_cap", "last_poll_at", "last_poll_summary", "poll_seconds"} <= set(status)
    assert status["working"] is True and status["account"] == ACCOUNT and status["sandbox_to"] == ACCOUNT
    assert (status["live_cases_today"], status["live_cases_cap"], status["sends_today"]) == (1, 1, 1)
    assert "token" not in str(status).lower()
    cases = api.get("/api/cases").json()["items"]
    assert [c["email_channel"] for c in cases] == ["gmail", "mock"]
    assert api.get("/api/cases?channel=gmail").json()["total"] == 1
    assert api.get("/api/cases?channel=x").status_code == 400
    detail = api.get(f"/api/cases/{cases[0]['id']}").json()
    assert detail["case"]["email_channel"] == "gmail"
    assert {"channel", "gmail_message_id", "gmail_thread_id", "intended_recipient", "delivered_to"} <= set(
        detail["emails"][0])
    gmail.reply(cases[0]["id"], "Yes please renew, same plan. Thank you!")
    poll = api.post("/api/gmail/poll").json()
    assert poll["classified"] == 1 and poll["items"][0]["case_id"] == cases[0]["id"]
    assert api.get("/api/overview").json()["email"]["last_poll_at"]


def test_live_cases_setting_on_the_config_api(api):
    item = next(i for i in api.get("/api/config").json()["items"] if i["key"] == "gmail_daily_live_cases")
    assert item["label"] == "Live Gmail cases per day" and item["value"] == 5 and (item["min"], item["max"]) == (0, 50)
    assert api.post("/api/config", json={"gmail_daily_live_cases": 51}).status_code == 400
    assert api.post("/api/config", json={"gmail_daily_live_cases": 0}).status_code == 200
    assert db.cfg("gmail_daily_live_cases") == "0"


def test_background_poller_only_runs_when_asked(gmail, monkeypatch):
    assert mailer.start_poller() is False          # GMAIL_POLL_SECONDS=0 in tests
    monkeypatch.setenv("GMAIL_POLL_SECONDS", "30")
    assert mailer.start_poller() is True
    mailer.stop_poller()
    assert not mailer._thread.is_alive()


def test_new_business_welcome_goes_live(gmail):
    ids = workflow.new_business("Tan Wei Liang", "weiliang@client.test", "AGIC", 2, 242.2, "Johor")
    rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (ids["case_id"],))
    assert rc["email_channel"] == "gmail"
    first = raw_message(gmail.sent_bodies[0])
    assert first["Subject"].startswith(f"[{ids['case_id']}] Welcome")
    assert "Intended for: weiliang@client.test (client)" in first.get_content()
    assert all(raw_message(b)["To"] == f"renewals.demo+{ids['case_id'].lower()}@gmail.com"
               for b in gmail.sent_bodies)
