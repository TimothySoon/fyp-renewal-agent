"""FastAPI layer between the dashboard and the database. The dashboard reads state and sends
staff actions (reply, resolve, config, new business, record edits, demo controls); the agent
work lives in workflow.py, record edits in records.py. Every list endpoint is paginated on the
server and returns {items, total}. List endpoints also take sort=<field>&dir=asc|desc, where
<field> must be one of that route's SORTS keys (no sort = the route's usual order).

Errors come back as HTTP 400 (bad input), 404 (not found) with {"detail": "<message>"}.

Email: EMAIL_MODE=mock|gmail (see mailer.py). /api/gmail/status and /api/gmail/poll, plus
`email_channel` on cases and channel/gmail fields on emails.
"""
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from fastapi.responses import FileResponse, HTMLResponse  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from . import db, importer, llm, mailer, records, workflow  # noqa: E402


@asynccontextmanager
async def lifespan(_app):
    """Background Gmail poller: only while serving (tests never enter this), stopped on exit."""
    mailer.start_poller()
    yield
    mailer.stop_poller()


app = FastAPI(title="Renewal Agent Prototype v2", lifespan=lifespan)
CURRENT_STAFF = "ST-01"  # no login in the prototype: Aisyah Rahman, Case Manager
DIST = db.BASE_DIR / "frontend" / "dist"
MAX_LIMIT = 500


def ensure_ready():
    """First start with an empty database: seed staff/insurers/config and import the data file."""
    if not db.one("SELECT 1 AS ok FROM Staff LIMIT 1"):
        workflow.clear_checkpoints()
        db.seed_base()
        importer.run_import()
    elif not db.one("SELECT 1 AS ok FROM Policy LIMIT 1"):
        report = db.get_json("import_report", {})
        if not report.get("ok"):  # file was missing last time; try again
            importer.run_import()


ensure_ready()
llm.warm_up()  # Modal only: start the GPU now, not on the first reply
mailer.connect()  # Gmail mode only; a problem shows in /api/gmail/status, it never stops the app


# ---------------------------------------------------------------- helpers

def _age(ts, until=None):
    if not ts:
        return None
    end = datetime.strptime(until, "%Y-%m-%d %H:%M:%S") if until else db.now()
    delta = end - datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
    hours = int(delta.total_seconds() // 3600)
    return f"{hours // 24}d {hours % 24}h" if hours >= 24 else f"{max(hours, 0)}h {max(int(delta.total_seconds() // 60) % 60, 0)}m"


def _days_left(end_date):
    return (date.fromisoformat(end_date) - db.today()).days if end_date else None


def _like(text):
    return f"%{text.strip()}%"


def _page(sql, args, limit, offset, order):
    total = db.one(f"SELECT COUNT(*) AS n FROM ({sql})", args)["n"]
    items = db.q(f"SELECT * FROM ({sql}) {order} LIMIT ? OFFSET ?", (*args, limit, offset))
    return items, total


def _staff():
    return db.one("SELECT * FROM Staff WHERE id=?", (CURRENT_STAFF,))


def _window():
    today = db.today()
    return today.isoformat(), (today + timedelta(days=int(db.cfg("scan_window_days")))).isoformat()


Limit = Query(50, ge=1, le=MAX_LIMIT)
Offset = Query(0, ge=0)
Sort = Query("", description="field to sort by (see SORTS)")
Dir = Query("asc", alias="dir", description="asc or desc")


def _text_id(col):
    """IDs like RC-00001 are zero-padded, so text order is numeric order; the length comes
    first so it stays right if a counter ever passes 99999."""
    return f"length({col}) {{dir}}, {col} {{dir}}"


# Sortable fields per list route: query value -> ORDER BY template over the route's output
# columns. Only these fixed strings reach the SQL; user input only picks a key.
SORTS = {
    "cases": {
        "id": _text_id("id"), "policy_id": _text_id("policy_id"),
        "client_name": "client_name {dir}", "source_policy_no": "source_policy_no {dir}",
        "premium": "premium {dir}", "end_date": "end_date {dir}", "days_left": "end_date {dir}",
        "status": "status {dir}", "badge": "badge {dir}", "intent": "intent {dir}",
        "confidence": "confidence {dir}", "reminder_count": "reminder_count {dir}",
        "handler": "handler {dir}", "created_at": "created_at {dir}",
        "last_contact_at": "last_contact_at {dir}", "email_channel": "email_channel {dir}",
    },
    "escalations": {
        "id": _text_id("id"), "case_id": _text_id("case_id"), "category": "category {dir}",
        "client_name": "client_name {dir}", "created_at": "created_at {dir}",
        # age = time open (until resolved); bigger age = older
        "age": "julianday(COALESCE(resolved_at, '{now}')) - julianday(created_at) {dir}",
        "staff_name": "staff_name {dir}", "end_date": "end_date {dir}", "status": "status {dir}",
        "resolved_at": "resolved_at {dir}",
    },
    "policies": {
        "id": _text_id("id"), "source_policy_no": "source_policy_no {dir}",
        "client_name": "client_name {dir}", "insurer": "insurer_id {dir}", "insurer_id": "insurer_id {dir}",
        "plan": "plan {dir}", "premium": "premium {dir}", "start_date": "start_date {dir}",
        "end_date": "end_date {dir}", "days_left": "end_date {dir}", "state": "state {dir}",
        "status": "status {dir}",
    },
    "audit": {
        "id": "id {dir}", "timestamp": "timestamp {dir}", "actor_name": "actor_name {dir}",
        "actor_type": "actor_type {dir}", "action": "action {dir}", "case_id": _text_id("case_id"),
        "policy_id": _text_id("policy_id"),
    },
    "clients": {
        "id": _text_id("id"), "name": "name {dir}", "email": "email {dir}", "phone": "phone {dir}",
        "state": "state {dir}", "policy_count": "policy_count {dir}", "created_at": "created_at {dir}",
    },
}


def _order(route, sort, direction, default, tiebreak="id"):
    """ORDER BY clause from a whitelisted sort key; `default` when no sort is given."""
    if direction not in ("asc", "desc"):
        raise HTTPException(400, "dir must be asc or desc")
    if not sort:
        return default
    fields = SORTS[route]
    if sort not in fields:
        raise HTTPException(400, f"cannot sort by {sort!r}; sort must be one of: {', '.join(fields)}")
    clause = fields[sort].format(dir=direction.upper(), now=db.stamp())
    if tiebreak and sort != tiebreak:
        clause += f", {tiebreak} {direction.upper()}"
    return "ORDER BY " + clause


# ---------------------------------------------------------------- cases

CASE_LIST_SQL = """
    SELECT rc.id, rc.policy_id, rc.kind, rc.status,
           badge(rc.status, rc.outcome, rc.reminder_count) AS badge,
           rc.outcome, rc.intent, rc.confidence, rc.reminder_count, rc.last_contact_at,
           rc.handler, rc.created_at, rc.resolved_at, rc.planned_reply, rc.email_channel,
           p.source_policy_no, p.end_date, p.premium, p.plan, p.insurer_id, p.state, p.data_flags,
           c.id AS client_id, c.name AS client_name, c.email AS client_email
    FROM RenewalCase rc
    JOIN Policy p ON p.id = rc.policy_id
    LEFT JOIN Client c ON c.id = p.client_id"""


def _case_row(r):
    r["days_left"] = _days_left(r.get("end_date"))
    r["flags"] = db.flags(r.pop("data_flags", ""))
    return r


@app.get("/api/cases")
def list_cases(badge: str = "All", q: str = "", insurer: str = "", intent: str = "", handler: str = "",
               channel: str = "", sort: str = Sort, direction: str = Dir, limit: int = Limit,
               offset: int = Offset):
    """Counts per badge respect q, insurer, intent, handler and channel (not the badge filter).
    intent=none matches cases with no reply classified yet. channel=mock|gmail."""
    order = _order("cases", sort, direction, "ORDER BY id")
    where, args = [], []
    if q.strip():
        where.append("(rc.id LIKE ? OR rc.policy_id LIKE ? OR p.source_policy_no LIKE ? OR c.name LIKE ?)")
        args += [_like(q)] * 4
    if insurer:
        where.append("p.insurer_id = ?")
        args.append(insurer)
    if intent:
        if intent == "none":
            where.append("rc.intent IS NULL")
        elif intent in llm.LABELS:
            where.append("rc.intent = ?")
            args.append(intent)
        else:
            raise HTTPException(400, f"intent must be none or one of {', '.join(llm.LABELS)}")
    if handler:
        where.append("rc.handler = ?")
        args.append(handler)
    if channel:
        if channel not in ("mock", "gmail"):
            raise HTTPException(400, "channel must be mock or gmail")
        where.append("COALESCE(rc.email_channel, 'mock') = ?")
        args.append(channel)
    base = CASE_LIST_SQL + (" WHERE " + " AND ".join(where) if where else "")
    counts = {b: 0 for b in db.BADGES}
    for r in db.q(f"SELECT badge, COUNT(*) AS n FROM ({base}) GROUP BY badge", args):
        counts[r["badge"]] = r["n"]
    if badge and badge != "All":
        if badge not in db.BADGES:
            raise HTTPException(400, f"badge must be All or one of {', '.join(db.BADGES)}")
        base = f"SELECT * FROM ({base}) WHERE badge = ?"
        args.append(badge)
    items, total = _page(base, args, limit, offset, order)
    return {"items": [_case_row(r) for r in items], "total": total, "counts": counts}


def _policy(policy_id):
    p = db.one(POLICY_SQL + " WHERE p.id = :id", {**_status_args(), "id": policy_id})
    if p:
        p["flags"] = db.flags(p["data_flags"])
        p["days_left"] = _days_left(p["end_date"])
    return p


@app.get("/api/cases/{case_id}")
def case_detail(case_id: str):
    rc = db.one(CASE_LIST_SQL + " WHERE rc.id = ?", (case_id,))
    if not rc:
        raise HTTPException(404, f"case {case_id} not found")
    policy = _policy(rc["policy_id"])
    escalations = db.q("SELECT e.*, s.name AS staff_name FROM EscalationCase e "
                       "LEFT JOIN Staff s ON s.id = e.assigned_staff_id "
                       "WHERE e.case_id=? ORDER BY e.id", (case_id,))
    for e in escalations:
        e["category_label"] = db.category_label(e["category"])
    return {
        "case": _case_row(rc),
        "policy": policy,
        "client": db.one("SELECT * FROM Client WHERE id=?", (policy["client_id"],)),
        "insurer": db.one("SELECT * FROM Insurer WHERE id=?", (policy["insurer_id"],)),
        "emails": db.q("SELECT * FROM EmailMessage WHERE case_id=? ORDER BY id", (case_id,)),
        "audit": db.q("SELECT * FROM AuditLog WHERE case_id=? ORDER BY id", (case_id,)),
        "escalations": escalations,
        "planned_reply": rc["planned_reply"],
        "can_plan_reply": rc["status"] in workflow.PLANNABLE,
    }


class Reply(BaseModel):
    text: str


@app.post("/api/cases/{case_id}/reply")
def client_reply(case_id: str, body: Reply):
    if not body.text.strip():
        raise HTTPException(400, "text is required")
    mailer.begin_run()
    try:
        workflow.receive_reply(case_id, body.text.strip())
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return case_detail(case_id)


@app.put("/api/cases/{case_id}/planned-reply")
def plan_reply(case_id: str, body: Reply):
    """Plan the client reply that Simulate replies will use for this case (picked first)."""
    text = body.text.strip()
    if not text:
        raise HTTPException(400, "text is required")
    if len(text) > 2000:
        raise HTTPException(400, "text must be 2000 characters or fewer")
    return _set_plan(case_id, text)


@app.delete("/api/cases/{case_id}/planned-reply")
def unplan_reply(case_id: str):
    return _set_plan(case_id, None)


def _set_plan(case_id, text):
    try:
        workflow.set_planned_reply(case_id, text, CURRENT_STAFF)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return case_detail(case_id)


@app.post("/api/classify")
def classify(body: Reply):
    """Try the classifier on any text without touching a case."""
    return llm.classify(body.text)


# ---------------------------------------------------------------- escalations

ESC_SQL = """
    SELECT e.*, rc.policy_id, rc.status AS case_status, p.source_policy_no, p.end_date,
           c.id AS client_id, c.name AS client_name, c.email AS client_email,
           c.phone AS client_phone, s.name AS staff_name
    FROM EscalationCase e
    JOIN RenewalCase rc ON rc.id = e.case_id
    JOIN Policy p ON p.id = rc.policy_id
    LEFT JOIN Client c ON c.id = p.client_id
    LEFT JOIN Staff s ON s.id = e.assigned_staff_id"""


def _esc_row(r):
    r["age"] = _age(r["created_at"], r.get("resolved_at"))
    r["category_label"] = db.category_label(r.get("category"))
    return r


CATEGORY_LIST = [{"key": k, "label": v} for k, v in db.CATEGORIES.items()]


@app.get("/api/escalations")
def list_escalations(status: str = "Open", q: str = "", category: str = "", sort: str = Sort,
                     direction: str = Dir, limit: int = Limit, offset: int = Offset):
    """`counts` per category respect status and q, not the category filter."""
    default = ("ORDER BY created_at, id" if status == "Open"
               else "ORDER BY COALESCE(resolved_at, created_at) DESC, id DESC")
    order = _order("escalations", sort, direction, default)
    where, args = [], []
    if status != "All":
        if status not in ("Open", "Resolved"):
            raise HTTPException(400, "status must be Open, Resolved or All")
        where.append("e.status = ?")
        args.append(status)
    if q.strip():
        where.append("(e.id LIKE ? OR e.case_id LIKE ? OR c.name LIKE ? OR p.source_policy_no LIKE ? "
                     "OR e.reason LIKE ?)")
        args += [_like(q)] * 5
    sql = ESC_SQL + (" WHERE " + " AND ".join(where) if where else "")
    counts = {k: 0 for k in db.CATEGORIES}
    for r in db.q(f"SELECT COALESCE(category, 'other') AS k, COUNT(*) AS n FROM ({sql}) GROUP BY k", args):
        counts[r["k"]] = counts.get(r["k"], 0) + r["n"]
    if category:
        if category not in db.CATEGORIES:
            raise HTTPException(400, f"category must be one of {', '.join(db.CATEGORIES)}")
        sql = f"SELECT * FROM ({sql}) WHERE category = ?"
        args.append(category)
    items, total = _page(sql, args, limit, offset, order)
    return {"items": [_esc_row(r) for r in items], "total": total, "counts": counts,
            "categories": CATEGORY_LIST}


@app.get("/api/escalations/{esc_id}")
def escalation_detail(esc_id: str):
    esc = db.one(ESC_SQL + " WHERE e.id = ?", (esc_id,))
    if not esc:
        raise HTTPException(404, f"escalation {esc_id} not found")
    detail = case_detail(esc["case_id"])
    inbound = [m for m in detail["emails"] if m["direction"] == "in"]
    return {
        "escalation": _esc_row(esc),
        "client_reply": ({"text": inbound[-1]["body"], "received_at": inbound[-1]["sent_at"]}
                         if inbound else None),
        **detail,
    }


class Resolve(BaseModel):
    outcome: str  # renewed | declined | other
    note: str = ""


@app.post("/api/escalations/{esc_id}/resolve")
def resolve(esc_id: str, body: Resolve):
    if body.outcome not in ("renewed", "declined", "other"):
        raise HTTPException(400, "outcome must be renewed, declined or other")
    try:
        workflow.resume_case(esc_id, body.outcome, CURRENT_STAFF, body.note.strip())
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return escalation_detail(esc_id)


# ---------------------------------------------------------------- audit

@app.get("/api/audit")
def audit_log(actor: str = "All", q: str = "", case_id: str = "", sort: str = Sort,
              direction: str = Dir, limit: int = Limit, offset: int = Offset):
    order = _order("audit", sort, direction, "ORDER BY id DESC")
    where, args = [], []
    if actor != "All":
        if actor not in ("System", "Staff"):
            raise HTTPException(400, "actor must be All, System or Staff")
        where.append("actor_type = ?")
        args.append(actor)
    if case_id:
        where.append("case_id = ?")
        args.append(case_id)
    if q.strip():
        where.append("(action LIKE ? OR detail LIKE ? OR case_id LIKE ? OR policy_id LIKE ? "
                     "OR actor_name LIKE ?)")
        args += [_like(q)] * 5
    sql = "SELECT * FROM AuditLog" + (" WHERE " + " AND ".join(where) if where else "")
    items, total = _page(sql, args, limit, offset, order)
    return {"items": items, "total": total}


# ---------------------------------------------------------------- config

EDITABLE = {
    "reminder_interval_days": {"label": "Reminder interval", "unit": "days", "min": 1, "max": 14, "step": 1},
    "max_reminder_count": {"label": "Max reminders before escalation", "unit": "reminders", "min": 1, "max": 5, "step": 1},
    "intent_confidence_threshold": {"label": "Intent confidence threshold", "unit": "", "min": 0.5, "max": 0.95, "step": 0.05},
    "scan_window_days": {"label": "Scan window", "unit": "days", "min": 7, "max": 90, "step": 1},
    "gmail_daily_live_cases": {"label": "Live Gmail cases per day", "unit": "cases", "min": 0, "max": 50, "step": 1},
}


def _config_items():
    rows = {r["key"]: r for r in db.q(
        "SELECT c.*, s.name AS staff_name FROM SystemConfig c LEFT JOIN Staff s ON s.id = c.updated_by "
        "WHERE c.key IN (%s)" % ",".join("?" * len(EDITABLE)), tuple(EDITABLE))}
    items = []
    for key, meta in EDITABLE.items():
        r = rows.get(key, {})
        raw = r.get("value") or db.DEFAULT_CONFIG[key]
        items.append({"key": key, **meta,
                      "value": float(raw) if key == "intent_confidence_threshold" else int(raw),
                      "default": float(db.DEFAULT_CONFIG[key]) if "." in db.DEFAULT_CONFIG[key] else int(db.DEFAULT_CONFIG[key]),
                      "updated_at": r.get("updated_at"), "updated_by": r.get("updated_by"),
                      "staff_name": r.get("staff_name")})
    return items


@app.get("/api/config")
def get_config():
    return {"items": _config_items(), "total": len(EDITABLE)}


@app.post("/api/config")
def save_config(body: dict):
    """Body: {key: value, ...}. All values are checked first; nothing is saved if one is bad."""
    if not body:
        raise HTTPException(400, "send at least one setting")
    clean = {}
    for key, value in body.items():
        if key not in EDITABLE:
            raise HTTPException(400, f"{key} is not editable")
        lo, hi = EDITABLE[key]["min"], EDITABLE[key]["max"]
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise HTTPException(400, f"{key} must be a number")
        if isinstance(value, bool) or number != number:
            raise HTTPException(400, f"{key} must be a number")
        if key == "intent_confidence_threshold":
            number = round(number, 2)
        elif number.is_integer():
            number = int(number)
        else:
            raise HTTPException(400, f"{key} must be a whole number")
        if not lo <= number <= hi:
            raise HTTPException(400, f"{key} must be between {lo} and {hi}")
        clean[key] = number
    staff = _staff()
    changed = []
    with workflow.WRITE_LOCK, db.transaction():
        for key, value in clean.items():
            old = db.cfg(key)
            if float(old) != float(value):
                db.set_cfg(key, value, CURRENT_STAFF)
                db.audit("Configuration changed", actor_type="Staff",
                         actor_name=f"{staff['name']} ({staff['id']})", detail=f"{key}: {old} -> {value}")
                changed.append({"key": key, "old": old, "new": str(value)})
    return {"ok": True, "changed": changed, "items": _config_items()}


# ---------------------------------------------------------------- policies

# Derived policy status. "In renewal" = has an open case; Renewed / Declined come from the
# latest closed case; otherwise it depends on the end date and the scan window.
POLICY_STATUSES = ["Active", "Expiring", "In renewal", "Renewed", "Declined", "Expired", "Invalid date"]
POLICY_SQL = """
    SELECT p.*, c.name AS client_name, c.email AS client_email, i.name AS insurer_name,
           lc.id AS case_id, lc.status AS case_status,
           CASE
             WHEN (',' || p.data_flags || ',') LIKE '%,bad_end_date,%' THEN 'Invalid date'
             WHEN lc.status IS NOT NULL AND lc.status != 'Closed' THEN 'In renewal'
             WHEN lc.outcome = 'renewed' AND lc.kind = 'renewal' THEN 'Renewed'
             WHEN lc.outcome = 'declined' THEN 'Declined'
             WHEN p.end_date < :today THEN 'Expired'
             WHEN p.end_date <= :win_end THEN 'Expiring'
             ELSE 'Active'
           END AS status
    FROM Policy p
    LEFT JOIN Client c ON c.id = p.client_id
    LEFT JOIN Insurer i ON i.id = p.insurer_id
    LEFT JOIN RenewalCase lc ON lc.id = (SELECT r.id FROM RenewalCase r WHERE r.policy_id = p.id
                                         ORDER BY r.created_at DESC, r.id DESC LIMIT 1)"""


def _status_args():
    today, win_end = _window()
    return {"today": today, "win_end": win_end}


@app.get("/api/policies")
def list_policies(q: str = "", insurer: str = "", state: str = "", status: str = "", flag: str = "",
                  sort: str = Sort, direction: str = Dir, limit: int = Limit, offset: int = Offset):
    order = _order("policies", sort, direction, "ORDER BY id")
    where, args = [], _status_args()
    if q.strip():
        where.append("(id LIKE :q OR source_policy_no LIKE :q OR client_name LIKE :q OR client_id LIKE :q)")
        args["q"] = _like(q)
    if insurer:
        where.append("insurer_id = :insurer")
        args["insurer"] = insurer
    if state:
        where.append("state IS NULL" if state == "Unknown" else "state = :state")
        args["state"] = state
    if flag:
        if flag not in importer.FLAGS:
            raise HTTPException(400, f"flag must be one of {', '.join(importer.FLAGS)}")
        where.append("(',' || data_flags || ',') LIKE :flag")
        args["flag"] = f"%,{flag},%"
    base = f"SELECT * FROM ({POLICY_SQL})" + (" WHERE " + " AND ".join(where) if where else "")
    counts = {s: 0 for s in POLICY_STATUSES}
    for r in db.q(f"SELECT status, COUNT(*) AS n FROM ({base}) GROUP BY status", args):
        counts[r["status"]] = r["n"]
    if status:
        if status not in POLICY_STATUSES:
            raise HTTPException(400, f"status must be one of {', '.join(POLICY_STATUSES)}")
        base = f"SELECT * FROM ({base}) WHERE status = :status"
        args["status"] = status
    total = db.one(f"SELECT COUNT(*) AS n FROM ({base})", args)["n"]
    items = db.q(f"SELECT * FROM ({base}) {order} LIMIT :limit OFFSET :offset",
                 {**args, "limit": limit, "offset": offset})
    for p in items:
        p["flags"] = db.flags(p.pop("data_flags"))
        p["days_left"] = _days_left(p["end_date"])
    return {"items": items, "total": total, "counts": counts}


@app.get("/api/policies/{policy_id}")
def policy_detail(policy_id: str):
    p = _policy(policy_id)
    if not p:
        raise HTTPException(404, f"policy {policy_id} not found")
    return {
        "policy": p,
        "client": db.one("SELECT * FROM Client WHERE id=?", (p["client_id"],)),
        "insurer": db.one("SELECT * FROM Insurer WHERE id=?", (p["insurer_id"],)),
        "cases": [_case_row(r) for r in db.q(CASE_LIST_SQL + " WHERE rc.policy_id = ? ORDER BY rc.id",
                                              (policy_id,))],
        "other_policies": db.q("SELECT id, source_policy_no, end_date, plan, insurer_id FROM Policy "
                               "WHERE client_id=? AND id != ? ORDER BY id", (p["client_id"], policy_id)),
        "audit": db.q("SELECT * FROM AuditLog WHERE policy_id=? ORDER BY id", (policy_id,)),
    }


def _record_call(fn, *args):
    try:
        return fn(*args)
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.patch("/api/policies/{policy_id}")
def edit_policy(policy_id: str, body: dict):
    """Body: any of records.POLICY_FIELDS. Checked in full, then saved together (or not at all).
    Data flags are recomputed. Returns {ok, changed: [{field, old, new}], ...policy detail}."""
    changed = _record_call(records.update_policy, policy_id, body, CURRENT_STAFF)
    return {"ok": True, "changed": changed, **policy_detail(policy_id)}


@app.post("/api/policies")
def add_policy(body: dict):
    """Add a policy for an existing client: client_id, insurer_id, start_date and end_date are
    required, the other POLICY_FIELDS optional. No case and no email: the scan picks it up."""
    pid = _record_call(records.add_policy, body, CURRENT_STAFF)
    return {"ok": True, "policy_id": pid, **policy_detail(pid)}


# ---------------------------------------------------------------- clients

CLIENT_LIST_SQL = """
    SELECT c.*, (SELECT COUNT(*) FROM Policy p WHERE p.client_id = c.id) AS policy_count
    FROM Client c"""


@app.get("/api/clients")
def list_clients(q: str = "", sort: str = Sort, direction: str = Dir, limit: int = Limit,
                 offset: int = Offset):
    order = _order("clients", sort, direction, "ORDER BY id")
    where, args = [], []
    if q.strip():
        where.append("(c.id LIKE ? OR c.name LIKE ? OR c.email LIKE ? OR c.phone LIKE ?)")
        args += [_like(q)] * 4
    sql = CLIENT_LIST_SQL + (" WHERE " + " AND ".join(where) if where else "")
    items, total = _page(sql, args, limit, offset, order)
    return {"items": items, "total": total}


@app.get("/api/clients/{client_id}")
def client_detail(client_id: str):
    client = db.one(CLIENT_LIST_SQL + " WHERE c.id = ?", (client_id,))
    if not client:
        raise HTTPException(404, f"client {client_id} not found")
    policies = db.q(f"SELECT * FROM ({POLICY_SQL}) WHERE client_id = :cid ORDER BY id",
                    {**_status_args(), "cid": client_id})
    for p in policies:
        p["flags"] = db.flags(p.pop("data_flags"))
        p["days_left"] = _days_left(p["end_date"])
    open_esc = [_esc_row(r) for r in db.q(ESC_SQL + " WHERE c.id = ? AND e.status = 'Open' "
                                          "ORDER BY e.created_at, e.id", (client_id,))]
    return {"client": client, "policies": policies, "open_escalations": open_esc}


@app.patch("/api/clients/{client_id}")
def edit_client(client_id: str, body: dict):
    """Body: any of name, email, phone, address, state (email may be sent empty to clear it).
    An open escalation is never resolved here, even if this fixes the missing email that
    caused it: staff resolve it in the escalation queue. Returns {ok, changed, ...client detail}."""
    changed = _record_call(records.update_client, client_id, body, CURRENT_STAFF)
    return {"ok": True, "changed": changed, **client_detail(client_id)}


# ---------------------------------------------------------------- overview

@app.get("/api/overview")
def overview():
    counts = {b: 0 for b in db.BADGES}
    for r in db.q("SELECT badge(status, outcome, reminder_count) AS b, COUNT(*) AS n "
                  "FROM RenewalCase GROUP BY b"):
        counts[r["b"]] = r["n"]
    today, win_end = _window()
    flag_counts = {f: 0 for f in importer.FLAGS}
    for r in db.q("SELECT data_flags FROM Policy WHERE data_flags != ''"):
        for f in db.flags(r["data_flags"]):
            flag_counts[f] = flag_counts.get(f, 0) + 1
    open_esc = db.q(ESC_SQL + " WHERE e.status = 'Open' ORDER BY e.created_at, e.id LIMIT 5")
    report = db.get_json("import_report", {})
    return {
        "counts": counts,
        "totals": {
            "policies": db.one("SELECT COUNT(*) AS n FROM Policy")["n"],
            "clients": db.one("SELECT COUNT(*) AS n FROM Client")["n"],
            "cases": db.one("SELECT COUNT(*) AS n FROM RenewalCase")["n"],
            "open_escalations": db.one("SELECT COUNT(*) AS n FROM EscalationCase WHERE status='Open'")["n"],
            "expiring_in_window": db.one(
                "SELECT COUNT(*) AS n FROM Policy WHERE end_date BETWEEN ? AND ? "
                "AND (',' || data_flags || ',') NOT LIKE '%,bad_end_date,%'", (today, win_end))["n"],
            "expired_history": db.one(
                "SELECT COUNT(*) AS n FROM Policy p WHERE p.end_date < ? AND NOT EXISTS "
                "(SELECT 1 FROM RenewalCase rc WHERE rc.policy_id = p.id)", (today,))["n"],
        },
        "data_flags": flag_counts,
        "needs_attention": [_esc_row(r) for r in open_esc],
        "recent": db.q("SELECT * FROM AuditLog ORDER BY id DESC LIMIT 8"),
        "last_run_at": db.cfg("last_run_at") or None,
        "emails_today": db.one("SELECT COUNT(*) AS n FROM EmailMessage WHERE direction='out' "
                               "AND sent_at LIKE ?", (today + "%",))["n"],
        "sim_date": today,
        "sim_offset": int(db.cfg("sim_day_offset")),
        "scan_window_days": int(db.cfg("scan_window_days")),
        "llm": {"enabled": llm.llm_enabled(), "model": llm.model_name() if llm.llm_enabled() else None,
                "mode": llm.mode()},
        "staff": _staff(),
        "email": mailer.status(),
        "import": {"ok": report.get("ok", False), "error": report.get("error"),
                   "policies_imported": report.get("policies_imported", 0),
                   "imported_at": report.get("imported_at")},
    }


# ---------------------------------------------------------------- Gmail

@app.get("/api/gmail/status")
def gmail_status():
    """{mode, working, state, account, sandbox_to, error, live_cases_today, live_cases_cap,
    sends_today, sends_cap, last_poll_at, last_poll_summary, poll_seconds}. Never secrets.
    state: off | ok | not_configured | needs_reauth | error."""
    return mailer.status()


@app.post("/api/gmail/poll")
def gmail_poll():
    """Check the Gmail inbox now. Returns {checked, matched, classified, not_waiting, unmatched,
    errors, items: [{gmail_id, case_id, result, intent?, status?}]}. 400 if Gmail is off or broken."""
    if mailer.mode() != "gmail":
        raise HTTPException(400, "Gmail is off (EMAIL_MODE is mock). See GMAIL_SETUP.md.")
    try:
        return mailer.poll_inbox()
    except RuntimeError as e:
        raise HTTPException(400, str(e))


# ---------------------------------------------------------------- reference data

@app.get("/api/insurers")
def insurers():
    items = db.q("SELECT i.*, (SELECT COUNT(*) FROM Policy p WHERE p.insurer_id = i.id) AS policies "
                 "FROM Insurer i ORDER BY i.id")
    return {"items": items, "total": len(items)}


@app.get("/api/states")
def states():
    return {"items": importer.STATES, "total": len(importer.STATES)}


@app.get("/api/import-report")
def import_report():
    return db.get_json("import_report", {"ok": False, "error": "No import has run yet."})


@app.get("/api/graph")
def graph():
    return {"mermaid": workflow.graph_mermaid()}


@app.get("/api/sample-replies")
def sample_replies(limit: int = Query(100, ge=1, le=MAX_LIMIT), offset: int = Offset):
    """File (or built-in) replies first, with numeric ids, then staff-written custom ones with
    ids like SR-00001. Each item has `custom: true|false`. `source` describes the non-custom part."""
    items, source = workflow.all_sample_replies()
    return {"items": items[offset:offset + limit], "total": len(items), "source": source,
            "custom_total": sum(1 for i in items if i["custom"])}


class SampleReplyIn(BaseModel):
    text: str
    expected_intent: str | None = None
    language: str | None = None


@app.post("/api/sample-replies")
def add_sample_reply(body: SampleReplyIn):
    """Save a custom reply in the database (never in sample_replies.json). Demo reset deletes it."""
    try:
        row = workflow.add_custom_reply(body.text, body.expected_intent, body.language, CURRENT_STAFF)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {**row, "custom": True}


@app.delete("/api/sample-replies/{reply_id}")
def delete_sample_reply(reply_id: str):
    """Custom replies only. A built-in/file reply id gives 400, an unknown custom id 404."""
    if not reply_id.startswith("SR-"):
        raise HTTPException(400, "only custom sample replies (ids like SR-00001) can be deleted")
    try:
        workflow.delete_custom_reply(reply_id, CURRENT_STAFF)
    except LookupError as e:
        raise HTTPException(404, str(e))
    return {"ok": True, "deleted": reply_id}


class NewBusiness(BaseModel):
    name: str
    email: str
    phone: str | None = None
    insurer_id: str
    plan: int
    premium: float
    state: str


@app.post("/api/new-business")
def add_new_business(body: NewBusiness):
    try:
        ids = workflow.new_business(body.name, body.email, body.insurer_id, body.plan, body.premium,
                                    body.state, body.phone, CURRENT_STAFF)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {**ids, **case_detail(ids["case_id"])}


# ---------------------------------------------------------------- demo controls

@app.post("/api/pipeline/run")
def run_pipeline():
    return workflow.run_pipeline()


class Advance(BaseModel):
    days: int = 1


@app.post("/api/clock/advance")
def advance(body: Advance):
    if not 1 <= body.days <= 60:
        raise HTTPException(400, "days must be between 1 and 60")
    runs = workflow.advance_clock(body.days)
    keys = ["created", "notices", "blocked", "reminders", "escalated_no_reply"]
    totals = {k: sum(r[k] for r in runs) for k in keys}
    return {"days": body.days, "sim_date": db.today().isoformat(),
            "sim_offset": int(db.cfg("sim_day_offset")), "totals": totals, "runs": runs,
            "summary": f"Clock +{body.days} day(s): " + ", ".join(f"{v} {k}" for k, v in totals.items())}


class Simulate(BaseModel):
    count: int = 10


@app.post("/api/demo/simulate-replies")
def simulate_replies(body: Simulate):
    if body.count < 1:
        raise HTTPException(400, "count must be at least 1")
    return workflow.simulate_replies(body.count)


@app.post("/api/demo/reset")
def reset():
    """Wipe everything and re-import. This includes custom sample replies and planned replies:
    nothing staff added survives a reset (kept simple on purpose)."""
    with workflow.WRITE_LOCK:
        workflow.clear_checkpoints()
        db.wipe()
        db.seed_base()
        report = importer.run_import()
    return {"ok": report["ok"], "import": report}


# ---------------------------------------------------------------- dashboard (React build)

NOT_BUILT = """<!doctype html><html><head><meta charset="utf-8"><title>Renewal Agent</title></head>
<body style="font-family:sans-serif;max-width:40rem;margin:3rem auto">
<h1>Renewal Agent Prototype v2</h1>
<p>The dashboard is not built yet (no <code>frontend/dist/index.html</code>).</p>
<p>The API is running. See <a href="/docs">/docs</a> for every route.</p></body></html>"""


@app.get("/", include_in_schema=False)
def index():
    if (DIST / "index.html").exists():
        return FileResponse(DIST / "index.html")
    return HTMLResponse(NOT_BUILT)


@app.get("/{path:path}", include_in_schema=False)
def dashboard_files(path: str):
    """Static files from frontend/dist; any other path returns index.html (client-side routing)."""
    if path == "api" or path.startswith("api/"):
        raise HTTPException(404, "unknown API route")
    if not (DIST / "index.html").exists():
        return HTMLResponse(NOT_BUILT, status_code=404)
    root = DIST.resolve()
    target = (root / path).resolve()
    if target.is_file() and root in target.parents:
        return FileResponse(target)
    return FileResponse(root / "index.html")
