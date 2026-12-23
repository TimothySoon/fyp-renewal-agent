"""An old database (before categories, planned replies and custom sample replies) is migrated
in place when the app opens it."""
import sqlite3

import pytest

from app import db

OLD_TABLES = """
CREATE TABLE RenewalCase (
    id TEXT PRIMARY KEY, policy_id TEXT, kind TEXT DEFAULT 'renewal', status TEXT NOT NULL,
    outcome TEXT, intent TEXT, confidence REAL, reminder_count INTEGER DEFAULT 0,
    last_contact_at TEXT, handler TEXT DEFAULT 'System', created_at TEXT, resolved_at TEXT
);
CREATE TABLE EscalationCase (
    id TEXT PRIMARY KEY, case_id TEXT, reason TEXT, detail TEXT, status TEXT,
    assigned_staff_id TEXT, outcome TEXT, note TEXT, created_at TEXT, resolved_at TEXT
);
CREATE INDEX ix_esc_case ON EscalationCase(case_id);
CREATE INDEX ix_esc_status ON EscalationCase(status);
"""

REASONS = {
    "ESC-00001": ("Missing required field(s): client email", "missing_data"),
    "ESC-00002": ("Client asked to change policy details", "change_request"),
    "ESC-00003": ("Client asked a question outside the agent's remit", "client_question"),
    "ESC-00004": ("Low confidence (0.6 < 0.75) on 'renewal_agreement'", "low_confidence"),
    "ESC-00005": ("No reply after 3 reminders", "no_reply"),
    "ESC-00006": ("Something unexpected", "other"),
}


def columns(c, table):
    return {r[1] for r in c.execute(f"PRAGMA table_info({table})")}


def test_old_database_is_migrated_on_open(tmp_path, monkeypatch):
    path = tmp_path / "renewals.db"
    old = sqlite3.connect(path)
    old.executescript(OLD_TABLES)
    old.execute("INSERT INTO RenewalCase(id,policy_id,status) VALUES('RC-00001','POL-00001','Notice Sent')")
    old.executemany("INSERT INTO EscalationCase(id,case_id,reason,status) VALUES(?,?,?,'Open')",
                    [(k, "RC-00001", reason) for k, (reason, _) in REASONS.items()])
    old.commit()
    old.close()

    monkeypatch.setattr(db, "DB_PATH", path)
    monkeypatch.setattr(db, "_conn", None)
    c = db.conn()  # what a server start does
    try:
        assert "category" in columns(c, "EscalationCase")
        assert "planned_reply" in columns(c, "RenewalCase")
        assert {"id", "text", "expected_intent", "language"} <= columns(c, "SampleReply")
        got = dict(c.execute("SELECT id, category FROM EscalationCase").fetchall())
        assert got == {k: cat for k, (_, cat) in REASONS.items()}
        # old rows are kept as they were
        assert c.execute("SELECT status FROM RenewalCase").fetchone()[0] == "Notice Sent"
        # running it again (next restart) changes nothing and does not fail
        db.migrate(c)
        assert dict(c.execute("SELECT id, category FROM EscalationCase").fetchall()) == got
    finally:
        c.close()


OLD_EMAIL_TABLES = """
CREATE TABLE RenewalCase (
    id TEXT PRIMARY KEY, policy_id TEXT, kind TEXT DEFAULT 'renewal', status TEXT NOT NULL,
    outcome TEXT, intent TEXT, confidence REAL, reminder_count INTEGER DEFAULT 0,
    last_contact_at TEXT, handler TEXT DEFAULT 'System', created_at TEXT, resolved_at TEXT,
    planned_reply TEXT
);
CREATE TABLE EmailMessage (
    id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT,
    direction TEXT, sender TEXT, recipient TEXT, subject TEXT, body TEXT, sent_at TEXT
);
CREATE INDEX ix_email_case ON EmailMessage(case_id);
"""


def test_database_from_before_gmail_is_migrated(tmp_path, monkeypatch):
    path = tmp_path / "renewals.db"
    old = sqlite3.connect(path)
    old.executescript(OLD_EMAIL_TABLES)
    old.execute("INSERT INTO RenewalCase(id,policy_id,status) VALUES('RC-00001','POL-00001','Notice Sent')")
    old.execute("INSERT INTO EmailMessage(case_id,direction,sender,recipient,subject,body,sent_at) "
                "VALUES('RC-00001','out','a@agency.test','c@client.test','Notice','Hi','2026-11-01 09:00:00')")
    old.commit()
    old.close()

    monkeypatch.setattr(db, "DB_PATH", path)
    monkeypatch.setattr(db, "_conn", None)
    c = db.conn()
    try:
        assert {"email_channel", "gmail_live_at"} <= columns(c, "RenewalCase")
        assert {"channel", "gmail_message_id", "gmail_thread_id", "intended_recipient",
                "delivered_to"} <= columns(c, "EmailMessage")
        assert {"gmail_message_id", "gmail_thread_id", "kind"} <= columns(c, "GmailSeen")
        # old cases and emails are mock; the old row keeps its values
        assert c.execute("SELECT email_channel FROM RenewalCase").fetchone()[0] == "mock"
        row = c.execute("SELECT channel, recipient, gmail_message_id FROM EmailMessage").fetchone()
        assert tuple(row) == ("mock", "c@client.test", None)
        indexes = {r[1]: r for r in c.execute("PRAGMA index_list(EmailMessage)")}
        assert indexes["ix_email_gmail_id"][2] == 1          # unique
        assert "ix_email_gmail_thread" in indexes
        # unique only when set: many NULL ids are fine, a repeated Gmail id is not
        c.execute("INSERT INTO EmailMessage(case_id, gmail_message_id) VALUES('RC-00001', NULL)")
        c.execute("INSERT INTO EmailMessage(case_id, gmail_message_id) VALUES('RC-00001', 'g1')")
        with pytest.raises(sqlite3.IntegrityError):
            c.execute("INSERT INTO EmailMessage(case_id, gmail_message_id) VALUES('RC-00001', 'g1')")
        db.migrate(c)   # next restart: no change, no error
    finally:
        c.close()
