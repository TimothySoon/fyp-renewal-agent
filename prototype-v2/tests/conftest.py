"""Test setup: a temporary data folder, the LLM switched off, and no network calls."""
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

# Must run before any `app` module is imported: db.py reads DATA_DIR at import time.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="renewal-test-")
os.environ["LLM_DISABLED"] = "1"
os.environ["OPENROUTER_API_KEY"] = ""
# Email: mock unless a test turns on the fake Gmail service; never the background poller.
os.environ["EMAIL_MODE"] = "mock"
os.environ["GMAIL_POLL_SECONDS"] = "0"
os.environ["GMAIL_SANDBOX_TO"] = ""
os.environ["GMAIL_MAX_SENDS_PER_DAY"] = "100"
os.environ["GMAIL_TOKEN_FILE"] = str(Path(os.environ["DATA_DIR"]) / "no-token.json")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import pytest  # noqa: E402

from app import db, mailer, workflow  # noqa: E402
from fake_gmail import FakeGmail  # noqa: E402


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def blocked(*a, **k):
        raise AssertionError("tests must not call the network")
    monkeypatch.setattr(httpx, "post", blocked)
    monkeypatch.setattr(httpx, "get", blocked)


@pytest.fixture
def fresh():
    """Empty database with only staff, insurers and default config (no imported data)."""
    workflow.clear_checkpoints()
    db.wipe()
    db.seed_base()
    return db


def make_policy(days_left, email="auto", name="Test Client", flags="", insurer="AGIC",
                policy_no="GAS-G0999999-WB-AGY-25", plan=2, premium=242.2):
    """Insert one client and one policy ending `days_left` days from the demo today."""
    cid, pid = db.next_id("CL"), db.next_id("POL")
    if email == "auto":
        email = f"{cid.lower()}@client.test"
    end = db.today() + timedelta(days=days_left)
    start = end - timedelta(days=364)
    db.x("INSERT INTO Client(id,name,email,phone,address,state,source) VALUES(?,?,?,?,?,?,?)",
         (cid, name, email, "012-345 6789", "Shah Alam, Selangor", "Selangor", "test"))
    db.x("INSERT INTO Policy(id,source_policy_no,client_id,insurer_id,type,plan,premium,start_date,"
         "end_date,state,data_flags,origin) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
         (pid, policy_no, cid, insurer, "SolarPro(R)", plan, premium, start.isoformat(),
          end.isoformat(), "Selangor", flags, "test"))
    return pid


def case_for(policy_id):
    return db.one("SELECT * FROM RenewalCase WHERE policy_id=? ORDER BY id DESC", (policy_id,))


@pytest.fixture
def api(fresh):
    """HTTP test client on a fresh database (no cases yet)."""
    from fastapi.testclient import TestClient
    from app import main
    return TestClient(main.app)


@pytest.fixture
def waiting_case(fresh):
    """A case that has had its notice and now waits for a reply."""
    pid = make_policy(10)
    workflow.run_pipeline()
    rc = case_for(pid)
    assert rc["status"] == "Notice Sent"
    return rc["id"]


@pytest.fixture
def gmail(fresh, monkeypatch):
    """Gmail mode with a fake Gmail service (no network). Yields the FakeGmail."""
    db.x("DELETE FROM GmailSeen")
    fake = FakeGmail()
    monkeypatch.setenv("EMAIL_MODE", "gmail")
    mailer.set_service_factory(lambda: fake)
    assert mailer.connect()
    yield fake
    mailer.set_service_factory(None)
    monkeypatch.setenv("EMAIL_MODE", "mock")
    mailer.connect()
