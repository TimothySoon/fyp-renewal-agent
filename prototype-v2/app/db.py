"""SQLite data layer: the 9 ERD tables (plus SampleReply for staff-written demo replies and
GmailSeen for the Gmail integration), base seed data, config, demo clock and small helpers.

Writes commit straight away unless they run inside `with db.transaction():`, which batches
them into one commit (used by the importer and the outreach steps that touch hundreds of rows).

An older database is migrated in place when the connection opens (see migrate()).
"""
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent          # prototype-v2/
DATA_DIR = Path(os.getenv("DATA_DIR") or BASE_DIR / "data")
DB_PATH = DATA_DIR / "renewals.db"
CHECKPOINT_PATH = DATA_DIR / "checkpoints.db"

_lock = threading.RLock()
_conn = None
_tx_depth = 0

SCHEMA = """
CREATE TABLE IF NOT EXISTS Client (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT, phone TEXT, address TEXT,
    state TEXT, source TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS Insurer (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, contact_email TEXT, phone TEXT
);
CREATE TABLE IF NOT EXISTS Staff (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT, role TEXT
);
CREATE TABLE IF NOT EXISTS Policy (
    id TEXT PRIMARY KEY,                 -- internal ID, e.g. POL-00001
    source_policy_no TEXT,               -- policy number from the data file (may be a placeholder)
    client_id TEXT REFERENCES Client(id),
    insurer_id TEXT REFERENCES Insurer(id),
    type TEXT, plan INTEGER,
    premium REAL,                        -- quoted premium shown to the client
    gross_premium REAL, service_tax REAL, stamp_duty REAL, total_payable REAL,
    start_date TEXT, end_date TEXT, period_text TEXT,
    state TEXT, capacity_kwp REAL,
    source_note TEXT,                    -- free text from the file, ignored by the agent
    data_flags TEXT DEFAULT '',          -- comma separated data quality flags
    source_row INTEGER, origin TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS RenewalCase (
    id TEXT PRIMARY KEY,
    policy_id TEXT REFERENCES Policy(id),
    kind TEXT DEFAULT 'renewal',         -- renewal | new_business
    status TEXT NOT NULL,
    outcome TEXT,
    intent TEXT,
    confidence REAL,
    reminder_count INTEGER DEFAULT 0,
    last_contact_at TEXT,
    handler TEXT DEFAULT 'System',
    created_at TEXT,
    resolved_at TEXT,
    planned_reply TEXT,                  -- demo: staff-planned client reply, used by simulate
    email_channel TEXT DEFAULT 'mock',   -- mock | gmail, chosen at the first outbound email
    gmail_live_at TEXT                   -- real time the case went live on Gmail (daily cap)
);
CREATE TABLE IF NOT EXISTS EmailMessage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT REFERENCES RenewalCase(id),
    direction TEXT, sender TEXT, recipient TEXT, subject TEXT, body TEXT, sent_at TEXT,
    channel TEXT DEFAULT 'mock',         -- mock | gmail
    gmail_message_id TEXT, gmail_thread_id TEXT,
    intended_recipient TEXT,             -- who the email is for (same as recipient)
    delivered_to TEXT                    -- where Gmail really sent it (the sandbox address)
);
CREATE TABLE IF NOT EXISTS AuditLog (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT, policy_id TEXT,
    actor_type TEXT, actor_name TEXT, action TEXT, detail TEXT, timestamp TEXT
);
CREATE TABLE IF NOT EXISTS SystemConfig (
    key TEXT PRIMARY KEY, value TEXT, updated_at TEXT, updated_by TEXT REFERENCES Staff(id)
);
CREATE TABLE IF NOT EXISTS EscalationCase (
    id TEXT PRIMARY KEY,
    case_id TEXT REFERENCES RenewalCase(id),
    reason TEXT, detail TEXT, status TEXT,
    assigned_staff_id TEXT REFERENCES Staff(id),
    outcome TEXT, note TEXT, created_at TEXT, resolved_at TEXT,
    category TEXT                        -- see CATEGORIES
);
CREATE TABLE IF NOT EXISTS SampleReply (  -- custom demo replies written by staff
    id TEXT PRIMARY KEY,                 -- SR-00001 (built-in/file replies use plain numbers)
    text TEXT NOT NULL, expected_intent TEXT, language TEXT,
    created_by TEXT REFERENCES Staff(id), created_at TEXT
);
CREATE TABLE IF NOT EXISTS GmailSeen (   -- every Gmail message the app sent or read
    gmail_message_id TEXT PRIMARY KEY,
    gmail_thread_id TEXT, case_id TEXT,
    kind TEXT,                           -- sent | reply | not_waiting | unmatched | own | stale | error
    rfc_message_id TEXT,                 -- Message-ID header, for In-Reply-To on the next send
    sender TEXT, subject TEXT, seen_at TEXT   -- seen_at is real time, not the demo clock
);
CREATE INDEX IF NOT EXISTS ix_policy_end ON Policy(end_date);
CREATE INDEX IF NOT EXISTS ix_policy_client ON Policy(client_id);
CREATE INDEX IF NOT EXISTS ix_policy_insurer ON Policy(insurer_id);
CREATE INDEX IF NOT EXISTS ix_policy_srcno ON Policy(source_policy_no);
CREATE INDEX IF NOT EXISTS ix_client_name ON Client(name);
CREATE INDEX IF NOT EXISTS ix_case_policy ON RenewalCase(policy_id);
CREATE INDEX IF NOT EXISTS ix_case_status ON RenewalCase(status);
CREATE INDEX IF NOT EXISTS ix_email_case ON EmailMessage(case_id);
CREATE INDEX IF NOT EXISTS ix_email_sent ON EmailMessage(sent_at);
CREATE INDEX IF NOT EXISTS ix_audit_case ON AuditLog(case_id);
CREATE INDEX IF NOT EXISTS ix_audit_policy ON AuditLog(policy_id);
CREATE INDEX IF NOT EXISTS ix_audit_actor ON AuditLog(actor_type);
CREATE INDEX IF NOT EXISTS ix_esc_case ON EscalationCase(case_id);
CREATE INDEX IF NOT EXISTS ix_esc_status ON EscalationCase(status);
"""

DEFAULT_CONFIG = {
    "reminder_interval_days": "3",
    "max_reminder_count": "3",
    "intent_confidence_threshold": "0.75",
    "scan_window_days": "60",
    "gmail_daily_live_cases": "5",   # cases per real day whose emails really go via Gmail
    "sim_day_offset": "0",   # demo clock: days added to the real date
    "last_run_at": "",
}

STAFF = [  # fictional staff; ST-01 is always the current user (no login)
    ("ST-01", "Aisyah Rahman", "aisyah@agency.test", "Case Manager"),
    ("ST-02", "Farah Zain", "farah@agency.test", "Renewal Officer"),
    ("ST-03", "Rajes Kumar", "rajes@agency.test", "Renewal Officer"),
]

INSURERS = [  # the two insurer codes in the data file, sandbox addresses only
    ("AGIC", "AGIC", "renewals@agic.test", "03-2000 1000"),
    ("TMI", "TMI", "renewals@tmi.test", "03-2000 2000"),
]


# Every lifecycle status maps to one dashboard badge here, and only here.
# It is also registered as the SQL function badge(status, outcome, reminder_count).
def badge_for(status, outcome, reminder_count):
    if status == "Closed":
        return {"renewed": "Renewed", "declined": "Cancelled"}.get(outcome, "Closed")
    if status == "Confirmed":
        return "Renewed"
    if status == "Declined":
        return "Cancelled"
    if status == "Escalated":
        return "Escalated"
    if status == "Notice Sent" and (reminder_count or 0) > 0:
        return "Reminded"
    return "Pending"


BADGES = ["Pending", "Reminded", "Escalated", "Renewed", "Cancelled", "Closed"]

# Why an escalation was opened. Set when it opens; older rows are backfilled from `reason`.
CATEGORIES = {
    "missing_data": "Missing data",        # required-field guard
    "change_request": "Change request",    # intent special_case_change
    "client_question": "Client question",  # intent special_case_query at/above the threshold
    "low_confidence": "Low confidence",    # below the threshold, or too short to act on
    "no_reply": "No reply",                # reminder cap reached
    "other": "Other",
}

# reason text written by workflow.py -> category (used for the backfill and as a fallback)
_REASON_PREFIXES = [
    ("Missing required field", "missing_data"),
    ("Client asked to change", "change_request"),
    ("Client asked a question", "client_question"),
    ("Low confidence", "low_confidence"),
    ("No reply after", "no_reply"),
]


def category_for_reason(reason):
    for prefix, key in _REASON_PREFIXES:
        if (reason or "").startswith(prefix):
            return key
    return "other"


def category_label(key):
    return CATEGORIES.get(key or "other", CATEGORIES["other"])


# Columns added after the first release: (table, column, type). migrate() adds any missing one.
ADDED_COLUMNS = [
    ("EscalationCase", "category", "TEXT"),
    ("RenewalCase", "planned_reply", "TEXT"),
    ("RenewalCase", "email_channel", "TEXT DEFAULT 'mock'"),
    ("RenewalCase", "gmail_live_at", "TEXT"),
    ("EmailMessage", "channel", "TEXT DEFAULT 'mock'"),
    ("EmailMessage", "gmail_message_id", "TEXT"),
    ("EmailMessage", "gmail_thread_id", "TEXT"),
    ("EmailMessage", "intended_recipient", "TEXT"),
    ("EmailMessage", "delivered_to", "TEXT"),
]


def migrate(c):
    """Bring an older database up to the current schema in place. Safe to run every start."""
    for table, column, kind in ADDED_COLUMNS:
        if column not in {r[1] for r in c.execute(f"PRAGMA table_info({table})")}:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
    rows = c.execute("SELECT id, reason FROM EscalationCase WHERE category IS NULL").fetchall()
    c.executemany("UPDATE EscalationCase SET category=? WHERE id=?",
                  [(category_for_reason(r[1]), r[0]) for r in rows])
    c.execute("CREATE INDEX IF NOT EXISTS ix_esc_category ON EscalationCase(category)")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ix_email_gmail_id ON EmailMessage(gmail_message_id) "
              "WHERE gmail_message_id IS NOT NULL")
    c.execute("CREATE INDEX IF NOT EXISTS ix_email_gmail_thread ON EmailMessage(gmail_thread_id)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_case_channel ON RenewalCase(email_channel)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_gmail_seen_thread ON GmailSeen(gmail_thread_id)")
    c.commit()


def conn():
    global _conn
    if _conn is None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute("PRAGMA synchronous=NORMAL")
        _conn.create_function("badge", 3, badge_for, deterministic=True)
        _conn.executescript(SCHEMA)
        migrate(_conn)
    return _conn


@contextmanager
def transaction():
    """Run many writes as one commit. Rolls back everything if the block raises."""
    global _tx_depth
    with _lock:
        _tx_depth += 1
        ok = False
        try:
            yield conn()
            ok = True
        finally:
            _tx_depth -= 1
            if _tx_depth == 0:
                conn().commit() if ok else conn().rollback()


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in conn().execute(sql, args).fetchall()]


def one(sql, args=()):
    rows = q(sql, args)
    return rows[0] if rows else None


def x(sql, args=()):
    with _lock:
        cur = conn().execute(sql, args)
        if _tx_depth == 0:
            conn().commit()
        return cur.lastrowid


def xmany(sql, rows):
    with _lock:
        conn().executemany(sql, rows)
        if _tx_depth == 0:
            conn().commit()


# ---------- config and simulated clock ----------

def cfg(key):
    row = one("SELECT value FROM SystemConfig WHERE key=?", (key,))
    return row["value"] if row else DEFAULT_CONFIG.get(key)


def set_cfg(key, value, staff_id=None):
    x("INSERT INTO SystemConfig(key,value,updated_at,updated_by) VALUES(?,?,?,?) "
      "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, "
      "updated_by=excluded.updated_by", (key, str(value), stamp(), staff_id))


def get_json(key, default=None):
    raw = cfg(key)
    return json.loads(raw) if raw else default


def set_json(key, value):
    set_cfg(key, json.dumps(value))


def now():
    return datetime.now() + timedelta(days=int(cfg("sim_day_offset") or 0))


def today():
    return now().date()


def stamp(dt=None):
    return (dt or now()).strftime("%Y-%m-%d %H:%M:%S")


def next_ids(prefix, n=1, width=5):
    """Reserve n IDs like RC-00001 from a counter in SystemConfig. Never reuses an ID."""
    key = f"seq:{prefix}"
    with _lock:
        row = one("SELECT value FROM SystemConfig WHERE key=?", (key,))
        start = int(row["value"]) if row else 0
        x("INSERT INTO SystemConfig(key,value) VALUES(?,?) "
          "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(start + n)))
    return [f"{prefix}-{i:0{width}d}" for i in range(start + 1, start + n + 1)]


def next_id(prefix, width=5):
    return next_ids(prefix, 1, width)[0]


# ---------- shared writes ----------

def audit(action, case_id=None, policy_id=None, actor_type="System", actor_name="System", detail=""):
    if case_id and not policy_id:
        row = one("SELECT policy_id FROM RenewalCase WHERE id=?", (case_id,))
        policy_id = row["policy_id"] if row else None
    x("INSERT INTO AuditLog(case_id,policy_id,actor_type,actor_name,action,detail,timestamp) "
      "VALUES(?,?,?,?,?,?,?)", (case_id, policy_id, actor_type, actor_name, action, detail, stamp()))


def log_email(case_id, direction, sender, recipient, subject, body, channel="mock",
              gmail_message_id=None, gmail_thread_id=None, intended_recipient=None, delivered_to=None):
    """Write one EmailMessage row. Outbound mail should go through mailer.send, not here."""
    return x("INSERT INTO EmailMessage(case_id,direction,sender,recipient,subject,body,sent_at,channel,"
             "gmail_message_id,gmail_thread_id,intended_recipient,delivered_to) "
             "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
             (case_id, direction, sender, recipient, subject, body, stamp(), channel,
              gmail_message_id, gmail_thread_id, intended_recipient or recipient, delivered_to))


CASE_CONTEXT_SQL = """
    SELECT rc.*, p.type, p.plan, p.premium, p.start_date, p.end_date, p.client_id, p.insurer_id,
           p.source_policy_no, p.state, p.data_flags,
           c.name AS client_name, c.email AS client_email, c.phone AS client_phone,
           c.address AS client_address,
           i.name AS insurer_name, i.contact_email AS insurer_email
    FROM RenewalCase rc
    JOIN Policy p ON p.id = rc.policy_id
    LEFT JOIN Client c ON c.id = p.client_id
    LEFT JOIN Insurer i ON i.id = p.insurer_id"""


def case_context(case_id):
    """Case joined with its policy, client and insurer (what most steps need)."""
    return one(CASE_CONTEXT_SQL + " WHERE rc.id = ?", (case_id,))


def flags(text):
    return [f for f in (text or "").split(",") if f]


# ---------- reset and base seed ----------

# GmailSeen is not listed on purpose: a demo reset must not forget which Gmail messages were
# already sent or read (the daily send limit and the "already processed" check use it).
TABLES = ["AuditLog", "EmailMessage", "EscalationCase", "RenewalCase", "Policy",
          "Client", "Insurer", "Staff", "SystemConfig", "SampleReply"]


def wipe():
    """Delete every row, including custom sample replies and planned replies (demo reset).
    GmailSeen is kept (see TABLES)."""
    with transaction() as c:
        for t in TABLES:
            c.execute(f"DELETE FROM {t}")
        c.execute("DELETE FROM sqlite_sequence")


def seed_base():
    """Config defaults, staff and the two insurers. Policies come from the importer."""
    with transaction():
        for k, v in DEFAULT_CONFIG.items():
            set_cfg(k, v)
        xmany("INSERT INTO Staff VALUES(?,?,?,?)", STAFF)
        xmany("INSERT INTO Insurer VALUES(?,?,?,?)", INSURERS)
