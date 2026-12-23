"""The renewal workflow.

Outbound outreach (scan, notice, send, reminders) is plain deterministic code run by the
pipeline step, batched into one commit per step so hundreds of cases take well under a second.
Everything after a client reply (classify, branch, escalate with a human pause, database
update, insurer notification, close) is a LangGraph graph, one thread per RenewalCase,
checkpointed to SQLite so a paused escalation survives a server restart.

Every outbound email goes through mailer.send (the one email seam). In mock mode it is only an
EmailMessage row; in Gmail mode a few capped cases also send to a sandbox inbox (see mailer.py).
Email bodies are templates; the LLM is only used to classify replies.
"""
import json
import random
import sqlite3
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import db, llm, mailer
from .importer import STATES

AGENCY_EMAIL = "renewals@agency.test"
SIGN_OFF = "\n\nRegards,\nRenewals Team\n(This is a sandbox email. Nothing was sent.)"

# One workflow action at a time (pipeline, reply, resolve, new business), so two dashboard
# clicks cannot create the same case twice.
WRITE_LOCK = threading.RLock()


# ---------------------------------------------------------------- helpers

def policy_ref(ctx):
    """The number the client knows: the insurer's policy number, or our ID if none is issued yet."""
    if ctx.get("source_policy_no") and "placeholder_policy_no" not in db.flags(ctx.get("data_flags")):
        return ctx["source_policy_no"]
    return ctx["policy_id"]


def add_year(d):
    try:
        return d.replace(year=d.year + 1)
    except ValueError:  # 29 Feb
        return d.replace(year=d.year + 1, day=28)


def dmy(iso):
    return date.fromisoformat(iso).strftime("%d/%m/%Y") if iso else "-"


def rm(amount):
    return f"RM{amount:,.2f}" if amount is not None else "(to be quoted)"


def _set_status(case_id, status, **extra):
    cols = ", ".join(f"{k}=?" for k in extra)
    db.x(f"UPDATE RenewalCase SET status=?{', ' + cols if cols else ''} WHERE id=?",
         (status, *extra.values(), case_id))


def _email_client(case_id, subject, body, ctx, kind):
    """Send a client email, or note in the audit log that the client has no email address."""
    if ctx["client_email"]:
        mailer.send(case_id, "out", AGENCY_EMAIL, ctx["client_email"], subject, body, kind)
        db.audit(f"Email sent to client: {subject}", case_id, ctx["policy_id"],
                 detail=f"to {ctx['client_email']} (sandbox)")
    else:
        db.audit("Client email skipped: no address on file", case_id, ctx["policy_id"], detail=subject)


# ---------------------------------------------------------------- email templates

def notice_email(ctx):
    plan = f"Plan {ctx['plan']}" if ctx.get("plan") else "your current plan"
    where = f" in {ctx['state']}" if ctx.get("state") else ""
    subject = f"Renewal notice: your {ctx['type']} solar PV policy {policy_ref(ctx)}"
    body = (f"Dear {ctx['client_name']},\n\nYour {ctx['type']} solar PV insurance ({plan}) for the "
            f"system{where}, policy {policy_ref(ctx)} with {ctx['insurer_name']}, ends on "
            f"{dmy(ctx['end_date'])}. The renewal premium is {rm(ctx['premium'])} "
            f"(including service tax and stamp duty).\n\nPlease reply to this email to tell us "
            f"if you want to renew. You can reply in English or Bahasa Melayu.{SIGN_OFF}")
    return subject, body


def reminder_email(ctx, n):
    subject = f"Reminder {n}: renewal of your solar PV policy {policy_ref(ctx)}"
    body = (f"Dear {ctx['client_name']},\n\nThis is a friendly reminder that your solar PV policy "
            f"{policy_ref(ctx)} ends on {dmy(ctx['end_date'])}. The renewal premium is "
            f"{rm(ctx['premium'])}. Please reply to tell us if you want to renew.{SIGN_OFF}")
    return subject, body


# ---------------------------------------------------------------- graph state

class CaseState(TypedDict, total=False):
    case_id: str
    trigger: str            # reply | no_reply | data_issue | new_business
    reply_text: str
    intent: str
    confidence: float
    route: str              # confirm | decline | escalate
    escalation_reason: str
    escalation_category: str  # a key of db.CATEGORIES
    escalation_id: str
    outcome: str            # renewed | declined | other
    staff_id: str
    staff_note: str


# ---------------------------------------------------------------- nodes

def classify_node(state: CaseState):
    case_id = state["case_id"]
    result = llm.classify(state["reply_text"])
    threshold = float(db.cfg("intent_confidence_threshold"))
    db.x("UPDATE RenewalCase SET intent=?, confidence=? WHERE id=?",
         (result["intent"], result["confidence"], case_id))
    db.audit(f"Intent classified: {result['intent']}", case_id,
             detail=f"confidence {result['confidence']} via {result['source']}. {result['reason']}")

    reason = category = None
    if result["confidence"] < threshold:
        reason = f"Low confidence ({result['confidence']} < {threshold}) on '{result['intent']}'"
        route, category = "escalate", "low_confidence"
    elif result["intent"] == "renewal_agreement":
        route = "confirm"
    elif result["intent"] == "renewal_decline":
        route = "decline"
    elif result["intent"] == "special_case_change":
        route, reason, category = "escalate", "Client asked to change policy details", "change_request"
    elif result["intent"] == "renewal_defer":
        route, reason, category = "escalate", "Client asked for more time to decide", "other"
    elif result["intent"] == "auto_reply":
        route, reason, category = "escalate", "Automatic reply, no answer from the client yet", "no_reply"
    else:
        route, reason = "escalate", "Client asked a question outside the agent's remit"
        category = "client_question" if result["intent"] == "special_case_query" else "other"
    if route != "escalate":  # rules that do not trust the model's confidence
        check = llm.staff_check(state["reply_text"])
        if check:
            route, (reason, category) = "escalate", check
    return {"intent": result["intent"], "confidence": result["confidence"],
            "route": route, "escalation_reason": reason, "escalation_category": category}


def open_escalation_node(state: CaseState):
    """Create the EscalationCase. Kept separate from the pause so it runs only once."""
    case_id = state["case_id"]
    ctx = db.case_context(case_id)
    staff = db.one("""SELECT s.*, (SELECT COUNT(*) FROM EscalationCase e
                                   WHERE e.assigned_staff_id = s.id AND e.status = 'Open') AS open_n
                      FROM Staff s WHERE s.id != 'ST-01' ORDER BY open_n, s.id LIMIT 1""")
    esc_id = db.next_id("ESC")
    category = state.get("escalation_category") or db.category_for_reason(state["escalation_reason"])
    with db.transaction():
        db.x("INSERT INTO EscalationCase(id,case_id,reason,detail,status,assigned_staff_id,created_at,"
             "category) VALUES(?,?,?,?,?,?,?,?)",
             (esc_id, case_id, state["escalation_reason"], state.get("reply_text", ""), "Open",
              staff["id"], db.stamp(), category))
        # an escalated case can no longer receive a reply, so a planned demo reply is dropped
        _set_status(case_id, "Escalated", handler=staff["name"], planned_reply=None)
        db.audit("Escalation case opened", case_id, ctx["policy_id"],
                 detail=f"{esc_id}: {state['escalation_reason']} (assigned to {staff['name']})")
        mailer.send(case_id, "internal", AGENCY_EMAIL, staff["email"],
                    f"[Escalation {esc_id}] {ctx['client_name']} / {policy_ref(ctx)}",
                    f"Case {case_id} needs your review.\nReason: {state['escalation_reason']}\n\n"
                    f"Client reply:\n{state.get('reply_text') or '(none)'}", "escalation")
    return {"escalation_id": esc_id}


def wait_for_staff_node(state: CaseState):
    """Human-in-the-loop pause. The graph stops here until the dashboard resumes it."""
    decision = interrupt({"case_id": state["case_id"], "escalation_id": state["escalation_id"]})
    return {"outcome": decision["outcome"], "staff_id": decision["staff_id"],
            "staff_note": decision.get("note", "")}


def apply_resolution_node(state: CaseState):
    staff = db.one("SELECT * FROM Staff WHERE id=?", (state["staff_id"],))
    with db.transaction():
        db.x("UPDATE EscalationCase SET status='Resolved', outcome=?, note=?, resolved_at=? WHERE id=?",
             (state["outcome"], state.get("staff_note", ""), db.stamp(), state["escalation_id"]))
        db.audit(f"Escalation resolved: {state['outcome']}", state["case_id"],
                 actor_type="Staff", actor_name=f"{staff['name']} ({staff['id']})",
                 detail=f"{state['escalation_id']}. Note: {state.get('staff_note') or '-'}")
    return {}


def confirm_node(state: CaseState):
    """Database Update task: extend the policy one year (or record new business) and confirm."""
    case_id = state["case_id"]
    ctx = db.case_context(case_id)
    with db.transaction():
        if state["trigger"] == "new_business":
            subject = f"Welcome: your {ctx['type']} solar PV policy {policy_ref(ctx)}"
            body = (f"Dear {ctx['client_name']},\n\nThank you for choosing us. Your {ctx['type']} "
                    f"solar PV cover (Plan {ctx['plan']}) with {ctx['insurer_name']} runs from "
                    f"{dmy(ctx['start_date'])} to {dmy(ctx['end_date'])}. The premium is "
                    f"{rm(ctx['premium'])}. The insurer will issue your policy number.{SIGN_OFF}")
            action, detail = "Database updated: new policy recorded", f"{ctx['start_date']} to {ctx['end_date']}"
            kind = "welcome"
        else:
            new_start = date.fromisoformat(ctx["end_date"]) + timedelta(days=1)
            new_end = add_year(new_start) - timedelta(days=1)
            db.x("UPDATE Policy SET start_date=?, end_date=?, period_text=? WHERE id=?",
                 (new_start.isoformat(), new_end.isoformat(),
                  f"{new_start:%d/%m/%Y} - {new_end:%d/%m/%Y}", ctx["policy_id"]))
            subject = f"Renewal confirmed: {policy_ref(ctx)}"
            body = (f"Dear {ctx['client_name']},\n\nThank you. Your {ctx['type']} solar PV policy "
                    f"{policy_ref(ctx)} is renewed from {new_start:%d/%m/%Y} to {new_end:%d/%m/%Y}. "
                    f"The premium is {rm(ctx['premium'])}. Your insurer, {ctx['insurer_name']}, "
                    f"will be informed.{SIGN_OFF}")
            action, detail = "Database updated: policy period extended", f"new end date {new_end}"
            kind = "confirmation"
        _email_client(case_id, subject, body, ctx, kind)
        _set_status(case_id, "Confirmed", resolved_at=db.stamp())
        db.audit(action, case_id, ctx["policy_id"], detail=detail)
    return {"outcome": "renewed"}


def notify_insurer_node(state: CaseState):
    """Insurer Notification task."""
    case_id = state["case_id"]
    ctx = db.case_context(case_id)
    kind = "New business" if state["trigger"] == "new_business" else "Renewal"
    number = ctx["source_policy_no"] if policy_ref(ctx) != ctx["policy_id"] else "to be issued by insurer"
    with db.transaction():
        mailer.send(case_id, "out", AGENCY_EMAIL, ctx["insurer_email"],
                    f"{kind} confirmation: {policy_ref(ctx)} ({ctx['client_name']})",
                    f"{kind} confirmed.\n\nAgency reference: {ctx['policy_id']}\n"
                    f"Policy number: {number}\nClient ID: {ctx['client_id']}\n"
                    f"Client: {ctx['client_name']}\nProduct: {ctx['type']} Plan {ctx['plan'] or '-'}\n"
                    f"Risk state: {ctx['state'] or '-'}\nPremium: {rm(ctx['premium'])}\n"
                    f"Period: {dmy(ctx['start_date'])} to {dmy(ctx['end_date'])}{SIGN_OFF}", "insurer")
        db.audit("Policy renewal confirmed: insurer notified" if kind == "Renewal"
                 else "New business: insurer notified", case_id, ctx["policy_id"],
                 detail=f"{ctx['insurer_name']} <{ctx['insurer_email']}>")
    return {}


def decline_node(state: CaseState):
    case_id = state["case_id"]
    ctx = db.case_context(case_id)
    with db.transaction():
        _email_client(case_id, f"Renewal cancelled: {policy_ref(ctx)}",
                      f"Dear {ctx['client_name']},\n\nWe have noted that you do not wish to renew "
                      f"your solar PV policy {policy_ref(ctx)}. Your cover ends on "
                      f"{dmy(ctx['end_date'])}. Reply to this email if you change your mind.{SIGN_OFF}",
                      ctx, "decline")
        _set_status(case_id, "Declined", resolved_at=db.stamp())
        db.audit("Renewal declined: policy will lapse", case_id, ctx["policy_id"],
                 detail=f"cover ends {ctx['end_date']}")
    return {"outcome": "declined"}


def close_node(state: CaseState):
    outcome = state.get("outcome", "other")
    with db.transaction():
        _set_status(state["case_id"], "Closed", outcome=outcome)
        if outcome == "other":
            # Design decision (not in the proposal): "Other" closes the case with no policy
            # change and no insurer email. Staff handle it outside the system.
            db.x("UPDATE RenewalCase SET resolved_at=? WHERE id=?", (db.stamp(), state["case_id"]))
        db.audit(f"Case closed ({outcome})", state["case_id"])
    return {}


# ---------------------------------------------------------------- edges

def route_entry(state: CaseState):
    return {"reply": "classify", "new_business": "confirm"}.get(state["trigger"], "open_escalation")


def route_after_classify(state: CaseState):
    return {"confirm": "confirm", "decline": "decline"}.get(state["route"], "open_escalation")


def route_after_resolution(state: CaseState):
    # Human outcome goes straight to the outcome states. No re-classification.
    return {"renewed": "confirm", "declined": "decline"}.get(state["outcome"], "close")


def build_graph(checkpointer):
    g = StateGraph(CaseState)
    g.add_node("classify", classify_node)
    g.add_node("open_escalation", open_escalation_node)
    g.add_node("wait_for_staff", wait_for_staff_node)
    g.add_node("apply_resolution", apply_resolution_node)
    g.add_node("confirm", confirm_node)
    g.add_node("notify_insurer", notify_insurer_node)
    g.add_node("decline", decline_node)
    g.add_node("close", close_node)

    g.add_conditional_edges(START, route_entry, ["classify", "open_escalation", "confirm"])
    g.add_conditional_edges("classify", route_after_classify, ["confirm", "decline", "open_escalation"])
    g.add_edge("open_escalation", "wait_for_staff")
    g.add_edge("wait_for_staff", "apply_resolution")
    g.add_conditional_edges("apply_resolution", route_after_resolution, ["confirm", "decline", "close"])
    g.add_edge("confirm", "notify_insurer")
    g.add_edge("notify_insurer", "close")
    g.add_edge("decline", "close")
    g.add_edge("close", END)

    return g.compile(checkpointer=checkpointer)


def open_saver(path=None):
    db.DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(path or db.CHECKPOINT_PATH, check_same_thread=False)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    saver = SqliteSaver(c)
    saver.setup()
    return saver


SAVER = open_saver()
GRAPH = build_graph(SAVER)


def clear_checkpoints():
    """Used by demo reset, so reused case IDs do not pick up old graph threads."""
    with SAVER.lock:
        for table in ("checkpoints", "writes"):
            SAVER.conn.execute(f"DELETE FROM {table}")
        SAVER.conn.commit()


def _thread(case_id):
    return {"configurable": {"thread_id": case_id}}


def run_case(case_id, trigger, **extra):
    GRAPH.invoke({"case_id": case_id, "trigger": trigger, **extra}, _thread(case_id))


def resume_case(esc_id, outcome, staff_id, note=""):
    """Resume the paused graph thread for an open escalation. Raises ValueError if it cannot."""
    with WRITE_LOCK:
        esc = db.one("SELECT * FROM EscalationCase WHERE id=?", (esc_id,))
        if not esc:
            raise LookupError(f"{esc_id} not found")
        if esc["status"] != "Open":
            raise ValueError(f"{esc_id} is not open")
        thread = _thread(esc["case_id"])
        mailer.begin_run()
        if not GRAPH.get_state(thread).next:
            raise ValueError(f"{esc_id} has no paused workflow to resume (checkpoint missing)")
        GRAPH.invoke(Command(resume={"outcome": outcome, "staff_id": staff_id, "note": note}), thread)


def graph_mermaid():
    return GRAPH.get_graph().draw_mermaid()


# ---------------------------------------------------------------- outreach (deterministic)

# The only fields that block a notice. Data flags (placeholder or duplicate policy number)
# are shown on the dashboard but do not block.
REQUIRED_FIELDS = {"client_name": "client name", "client_email": "client email",
                   "end_date": "end date", "insurer_name": "insurer"}


def missing_fields(ctx):
    return [label for f, label in REQUIRED_FIELDS.items() if not ctx.get(f)]


def scan():
    """Create a RenewalCase for each policy ending inside the window with no recent case."""
    window = int(db.cfg("scan_window_days"))
    today = db.today()
    rows = db.q("""
        SELECT p.id, p.end_date FROM Policy p
        WHERE p.end_date BETWEEN ? AND ?
          AND (',' || p.data_flags || ',') NOT LIKE '%,bad_end_date,%'
          AND NOT EXISTS (SELECT 1 FROM RenewalCase rc WHERE rc.policy_id = p.id
                          AND (rc.status != 'Closed' OR rc.created_at >= ?))
        ORDER BY p.end_date, p.id""",
                (today.isoformat(), (today + timedelta(days=window)).isoformat(),
                 (today - timedelta(days=window)).isoformat()))
    if not rows:
        return 0
    ids = db.next_ids("RC", len(rows))
    now = db.stamp()
    with db.transaction():
        db.xmany("INSERT INTO RenewalCase(id,policy_id,kind,status,created_at) VALUES(?,?,?,?,?)",
                 [(cid, p["id"], "renewal", "Scanned", now) for cid, p in zip(ids, rows)])
        db.xmany("INSERT INTO AuditLog(case_id,policy_id,actor_type,actor_name,action,detail,timestamp) "
                 "VALUES(?,?,?,?,?,?,?)",
                 [(cid, p["id"], "System", "System", "Renewal case created",
                   f"policy ends {p['end_date']}", now) for cid, p in zip(ids, rows)])
    return len(rows)


def send_notices():
    """Send a notice for every Scanned case. Cases missing a required field are escalated.
    Cases go in ID order (= earliest end date first), so those are the first to go live on Gmail."""
    rows = db.q(db.CASE_CONTEXT_SQL + " WHERE rc.status = 'Scanned' ORDER BY rc.id")
    now = db.stamp()
    blocked, emails, audits, updates = [], [], [], []
    for ctx in rows:
        missing = missing_fields(ctx)
        if missing:  # guard: never send an incomplete notice
            blocked.append((ctx["id"], f"Missing required field(s): {', '.join(missing)}"))
            continue
        subject, body = notice_email(ctx)
        emails.append((ctx["id"], "out", AGENCY_EMAIL, ctx["client_email"], subject, body, "notice"))
        audits.append((ctx["id"], ctx["policy_id"], "System", "System", "Renewal notice generated", "", now))
        audits.append((ctx["id"], ctx["policy_id"], "System", "System", "Outreach email sent",
                       f"to {ctx['client_email']} (sandbox)", now))
        updates.append(("Notice Sent", now, ctx["id"]))
    with db.transaction():
        db.xmany("INSERT INTO AuditLog(case_id,policy_id,actor_type,actor_name,action,detail,timestamp) "
                 "VALUES(?,?,?,?,?,?,?)", audits)
        for email in emails:
            mailer.send(*email)
        db.xmany("UPDATE RenewalCase SET status=?, last_contact_at=? WHERE id=?", updates)
    for case_id, reason in blocked:
        db.audit("Notice blocked: required field missing", case_id, detail=reason)
        run_case(case_id, "data_issue", escalation_reason=reason, escalation_category="missing_data")
    return len(updates), len(blocked)


def send_reminders():
    """Remind cases with no reply after the interval; escalate those that hit the cap."""
    interval = int(db.cfg("reminder_interval_days"))
    cap = int(db.cfg("max_reminder_count"))
    due_before = db.stamp(db.now() - timedelta(days=interval))
    rows = db.q(db.CASE_CONTEXT_SQL + " WHERE rc.status = 'Notice Sent' AND rc.last_contact_at <= ? "
                "ORDER BY rc.id", (due_before,))
    now = db.stamp()
    capped, emails, audits, updates = [], [], [], []
    for ctx in rows:
        if ctx["reminder_count"] >= cap:
            capped.append((ctx["id"], f"No reply after {ctx['reminder_count']} reminders"))
            continue
        n = ctx["reminder_count"] + 1
        subject, body = reminder_email(ctx, n)
        emails.append((ctx["id"], "out", AGENCY_EMAIL, ctx["client_email"], subject, body, "reminder"))
        audits.append((ctx["id"], ctx["policy_id"], "System", "System", f"Reminder {n} sent",
                       f"to {ctx['client_email']} (sandbox)", now))
        updates.append((n, now, ctx["id"]))
    with db.transaction():
        db.xmany("INSERT INTO AuditLog(case_id,policy_id,actor_type,actor_name,action,detail,timestamp) "
                 "VALUES(?,?,?,?,?,?,?)", audits)
        for email in emails:
            mailer.send(*email)
        db.xmany("UPDATE RenewalCase SET reminder_count=?, last_contact_at=? WHERE id=?", updates)
    for case_id, reason in capped:
        run_case(case_id, "no_reply", escalation_reason=reason, escalation_category="no_reply")
    return len(updates), len(capped)


def run_pipeline():
    """One scheduler tick: Gmail inbox check (so a reply stops the next reminder), scan,
    notices, reminders. Returns counts and a one-line summary."""
    with WRITE_LOCK:
        t0 = time.perf_counter()
        mailer.begin_run()
        poll = None
        if mailer.ready():
            try:
                poll = mailer.poll_inbox()
            except Exception as e:  # Gmail never stops the pipeline
                poll = {"errors": 1, "error": mailer.short_error(e)}
        created = scan()
        sent, blocked = send_notices()
        reminded, escalated = send_reminders()
        db.set_cfg("last_run_at", db.stamp())
        summary = (f"{created} scanned, {sent} notices, {blocked} blocked (missing data), "
                   f"{reminded} reminders, {escalated} escalated (no reply)")
        db.audit("Pipeline run", detail=summary)
        return {"created": created, "notices": sent, "blocked": blocked, "reminders": reminded,
                "escalated_no_reply": escalated, "sim_date": db.today().isoformat(),
                "duration_ms": round((time.perf_counter() - t0) * 1000), "summary": summary,
                "email": {"mode": mailer.mode(), **mailer.run_counts(),
                          "poll": {k: v for k, v in poll.items() if k != "items"} if poll else None}}


def advance_clock(days):
    """Move the demo clock forward one day at a time, running the pipeline each day."""
    runs = []
    with WRITE_LOCK:
        for _ in range(days):
            db.set_cfg("sim_day_offset", int(db.cfg("sim_day_offset")) + 1)
            runs.append(run_pipeline())
    return runs


# ---------------------------------------------------------------- intake and new business

def is_waiting(rc):
    """True if the case can take a client reply now."""
    return bool(rc) and rc["status"] == "Notice Sent"


def receive_reply(case_id, text, gmail_message_id=None, gmail_thread_id=None, subject=None,
                  delivered_to=None):
    """Log a client reply and run the graph on it. The gmail_* arguments are set when the reply
    came from the Gmail inbox (mailer.poll_inbox); a typed or simulated reply leaves them out."""
    with WRITE_LOCK:
        rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (case_id,))
        if not rc:
            raise LookupError(f"{case_id} not found")
        if not is_waiting(rc):
            raise ValueError(f"{case_id} is not waiting for a reply (status {rc['status']})")
        ctx = db.case_context(case_id)
        with db.transaction():
            db.log_email(case_id, "in", ctx["client_email"], AGENCY_EMAIL,
                         subject or f"Re: renewal of {policy_ref(ctx)}", text,
                         channel="gmail" if gmail_message_id else "mock",
                         gmail_message_id=gmail_message_id, gmail_thread_id=gmail_thread_id,
                         delivered_to=delivered_to)
            # any reply uses up a planned demo reply
            _set_status(case_id, "Awaiting Reply", last_contact_at=db.stamp(), planned_reply=None)
            db.audit("Client reply received", case_id, ctx["policy_id"],
                     detail="via Gmail" if gmail_message_id else "")
        run_case(case_id, "reply", reply_text=text)


# A planned reply only makes sense while the case can still get a client reply.
PLANNABLE = ("Scanned", "Notice Sent")


def set_planned_reply(case_id, text, staff_id="ST-01"):
    """Save (text) or clear (None) the reply that simulate_replies will use for this case."""
    with WRITE_LOCK:
        rc = db.one("SELECT * FROM RenewalCase WHERE id=?", (case_id,))
        if not rc:
            raise LookupError(f"{case_id} not found")
        if rc["status"] not in PLANNABLE:
            raise ValueError(f"{case_id} cannot receive a reply any more (status {rc['status']})")
        if text == rc["planned_reply"]:
            return  # nothing to change, nothing to log
        staff = db.one("SELECT * FROM Staff WHERE id=?", (staff_id,))
        with db.transaction():
            db.x("UPDATE RenewalCase SET planned_reply=? WHERE id=?", (text, case_id))
            db.audit("Planned reply saved" if text else "Planned reply removed", case_id,
                     actor_type="Staff", actor_name=f"{staff['name']} ({staff['id']})",
                     detail=text or f"was: {rc['planned_reply'] or '(none)'}")


def new_business(name, email, insurer_id, plan, premium, state, phone=None, staff_id="ST-01"):
    """Staff enter a new client and SolarPro policy; it goes straight to update + notify."""
    name, email, state = (name or "").strip(), (email or "").strip(), (state or "").strip()
    if not name:
        raise ValueError("name is required")
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ValueError("a valid email is required")
    if not db.one("SELECT 1 AS ok FROM Insurer WHERE id=?", (insurer_id,)):
        raise ValueError(f"unknown insurer {insurer_id!r}")
    if not isinstance(plan, int) or not 1 <= plan <= 9:
        raise ValueError("plan must be a whole number from 1 to 9")
    if premium is None or premium <= 0:
        raise ValueError("premium must be more than 0")
    if state not in STATES:
        raise ValueError(f"state must be one of: {', '.join(STATES)}")
    staff = db.one("SELECT * FROM Staff WHERE id=?", (staff_id,))
    with WRITE_LOCK:
        mailer.begin_run()
        cid, pid, case_id = db.next_id("CL"), db.next_id("POL"), db.next_id("RC")
        start = db.today()
        end = add_year(start) - timedelta(days=1)
        now = db.stamp()
        with db.transaction():
            db.x("INSERT INTO Client(id,name,email,phone,address,state,source,created_at) "
                 "VALUES(?,?,?,?,?,?,?,?)", (cid, name, email, phone, state, state, "new_business", now))
            db.x("""INSERT INTO Policy(id,client_id,insurer_id,type,plan,premium,start_date,end_date,
                    period_text,state,data_flags,origin,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 (pid, cid, insurer_id, "SolarPro(R)", plan, round(premium, 2), start.isoformat(),
                  end.isoformat(), f"{start:%d/%m/%Y} - {end:%d/%m/%Y}", state, "", "new_business", now))
            db.x("INSERT INTO RenewalCase(id,policy_id,kind,status,handler,created_at) VALUES(?,?,?,?,?,?)",
                 (case_id, pid, "new_business", "Confirmed", staff["name"], now))
            db.audit("New business entered", case_id, pid, actor_type="Staff",
                     actor_name=f"{staff['name']} ({staff['id']})",
                     detail=f"{name}, SolarPro(R) Plan {plan}, {insurer_id}, {rm(premium)}, {state}")
        run_case(case_id, "new_business")
    return {"case_id": case_id, "policy_id": pid, "client_id": cid}


# ---------------------------------------------------------------- simulated replies (demo)

SAMPLE_FILE = Path(__file__).resolve().parent / "sample_replies.json"

BUILTIN_REPLIES = [
    {"id": 1, "text": "Yes please renew my solar panel insurance, same plan as last year. Thank you!",
     "expected_intent": "renewal_agreement", "language": "en"},
    {"id": 2, "text": "Ok boleh, sila teruskan renew untuk tahun depan.",
     "expected_intent": "renewal_agreement", "language": "ms"},
    {"id": 3, "text": "Tak nak renew lah, rumah dah jual bulan lepas.",
     "expected_intent": "renewal_decline", "language": "ms"},
    {"id": 4, "text": "We removed the solar panels last month so please do not renew.",
     "expected_intent": "renewal_decline", "language": "en"},
    {"id": 5, "text": "Can renew, but please upgrade me to plan 4 because I added 6 more panels.",
     "expected_intent": "special_case_change", "language": "en"},
    {"id": 6, "text": "Ok renew, tapi tolong tukar alamat surat-menyurat saya ke Shah Alam.",
     "expected_intent": "special_case_change", "language": "mixed"},
    {"id": 7, "text": "Before I renew, does the policy cover inverter breakdown from a lightning strike?",
     "expected_intent": "special_case_query", "language": "en"},
    {"id": 8, "text": "Berapa premium kalau saya ambil plan 2?",
     "expected_intent": "special_case_query", "language": "ms"},
    {"id": 9, "text": "noted", "expected_intent": "special_case_query", "language": "en"},
    {"id": 10, "text": "ok", "expected_intent": "renewal_agreement", "language": "en"},
]


def load_sample_replies():
    """Return (replies, source). Reads app/sample_replies.json if present, else the built-in list."""
    if SAMPLE_FILE.exists():
        try:
            data = json.loads(SAMPLE_FILE.read_text(encoding="utf-8"))
            items = [{"id": d.get("id", n), "text": str(d["text"]),
                      "expected_intent": d.get("expected_intent"), "language": d.get("language")}
                     for n, d in enumerate(data, start=1)
                     if isinstance(d, dict) and str(d.get("text") or "").strip()]
            if items:
                return items, "file"
        except (ValueError, TypeError, OSError):
            pass
        return BUILTIN_REPLIES, "built-in (sample_replies.json unreadable)"
    return BUILTIN_REPLIES, "built-in"


def custom_replies():
    """Staff-written replies from the SampleReply table (ids SR-00001, never plain numbers)."""
    return [{**r, "custom": True} for r in db.q(
        "SELECT id, text, expected_intent, language, created_by, created_at FROM SampleReply ORDER BY id")]


def all_sample_replies():
    """(file or built-in replies, then custom ones; each with a `custom` flag), source."""
    items, source = load_sample_replies()
    return [{**r, "custom": False} for r in items] + custom_replies(), source


def add_custom_reply(text, expected_intent=None, language=None, staff_id="ST-01"):
    text = (text or "").strip()
    language = (language or "").strip() or None
    if not text:
        raise ValueError("text is required")
    if len(text) > 2000:
        raise ValueError("text must be 2000 characters or fewer")
    if expected_intent not in (None, "") and expected_intent not in llm.LABELS:
        raise ValueError(f"expected_intent must be empty or one of: {', '.join(llm.LABELS)}")
    if language and len(language) > 20:
        raise ValueError("language must be 20 characters or fewer")
    staff = db.one("SELECT * FROM Staff WHERE id=?", (staff_id,))
    rid = db.next_id("SR")
    with db.transaction():
        db.x("INSERT INTO SampleReply(id,text,expected_intent,language,created_by,created_at) "
             "VALUES(?,?,?,?,?,?)", (rid, text, expected_intent or None, language, staff_id, db.stamp()))
        db.audit("Sample reply added", actor_type="Staff", actor_name=f"{staff['name']} ({staff['id']})",
                 detail=f"{rid}: {text}")
    return db.one("SELECT * FROM SampleReply WHERE id=?", (rid,))


def delete_custom_reply(reply_id, staff_id="ST-01"):
    row = db.one("SELECT * FROM SampleReply WHERE id=?", (reply_id,))
    if not row:
        raise LookupError(f"custom sample reply {reply_id} not found (built-in replies cannot be deleted)")
    staff = db.one("SELECT * FROM Staff WHERE id=?", (staff_id,))
    with db.transaction():
        db.x("DELETE FROM SampleReply WHERE id=?", (reply_id,))
        db.audit("Sample reply deleted", actor_type="Staff", actor_name=f"{staff['name']} ({staff['id']})",
                 detail=f"{reply_id}: {row['text']}")


LLM_CAP = 20      # OpenRouter free tier allows about 50 LLM calls a day
MODAL_CAP = 50    # own GPU: no daily limit, but each call costs GPU time
OFFLINE_CAP = 200
CAP_REASON = {"openrouter": "the OpenRouter free tier allows about 50 calls a day",
              "modal": "each Modal LLM call uses paid GPU time"}


def simulate_replies(count):
    """Feed `count` waiting cases a reply each. Cases with a planned reply go first and get that
    text (then it is cleared); the rest are random cases with a random sample reply (file or
    built-in plus custom ones). Returns a per-case summary."""
    which = llm.provider()
    cap = {"openrouter": LLM_CAP, "modal": MODAL_CAP}.get(which, OFFLINE_CAP)
    n = max(1, min(int(count), cap))
    note = (f"Capped at {cap} per call because {CAP_REASON[which]}." if int(count) > cap and which else
            f"Capped at {cap} per call." if int(count) > cap else "")
    replies, source = all_sample_replies()
    rng = random.Random()
    items = []
    with WRITE_LOCK:
        mailer.begin_run()
        cases = db.q("SELECT id, planned_reply FROM RenewalCase WHERE status='Notice Sent' "
                     "ORDER BY planned_reply IS NULL, RANDOM() LIMIT ?", (n,))
        if len(cases) < n:
            note = (note + " " if note else "") + f"Only {len(cases)} case(s) were waiting for a reply."
        for row in cases:
            if row["planned_reply"]:
                sample = {"id": None, "text": row["planned_reply"], "planned": True}
            else:
                sample = {**rng.choice(replies), "planned": False}
            receive_reply(row["id"], sample["text"])  # also clears the planned reply
            after = db.one("SELECT rc.*, c.name AS client_name FROM RenewalCase rc "
                           "JOIN Policy p ON p.id = rc.policy_id LEFT JOIN Client c ON c.id = p.client_id "
                           "WHERE rc.id=?", (row["id"],))
            items.append({"case_id": row["id"], "client_name": after["client_name"],
                          "reply_id": sample["id"], "text": sample["text"],
                          "planned": sample["planned"], "custom": sample.get("custom", False),
                          "language": sample.get("language"),
                          "expected_intent": sample.get("expected_intent"),
                          "intent": after["intent"], "confidence": after["confidence"],
                          "match": (after["intent"] == sample.get("expected_intent")
                                    if sample.get("expected_intent") else None),
                          "status": after["status"],
                          "badge": db.badge_for(after["status"], after["outcome"], after["reminder_count"])})
    return {"requested": int(count), "processed": len(items), "cap": cap,
            "capped": int(count) > cap, "note": note.strip(), "source": source,
            "llm_enabled": llm.llm_enabled(), "items": items}
