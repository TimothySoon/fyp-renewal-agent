"""Email seam: every outbound email goes through send(), and poll_inbox() reads replies.

EMAIL_MODE=mock (the default) keeps the old behaviour: an email is only an EmailMessage row.
EMAIL_MODE=gmail also sends some emails through the Gmail API, with three guards:

1. Sandbox only. The real To is always the sandbox address with a per-case tag
   (name+rc-00001@domain), never the client, insurer or staff address. A hard check right
   before the API call refuses anything else.
2. Few live cases. A case goes live (email_channel='gmail') at its first email (notice or
   new-business welcome) only while fewer than `gmail_daily_live_cases` cases went live today.
   All later emails of that case use Gmail; every other case stays mock.
3. A hard daily cap on real sends (GMAIL_MAX_SENDS_PER_DAY). Past it, emails are mock.

Gmail problems never stop the workflow: the email is written as mock and one audit note is
written per run (begin_run() starts a run). Secrets (token, client secret) are never logged.

Daily counts use the real date, not the demo clock, because they protect a real account.
"""
import base64
import html
import os
import re
import threading
import time
from datetime import datetime
from email.message import EmailMessage
from email.utils import getaddresses, make_msgid, parseaddr
from pathlib import Path

from . import db

SCOPES = ["https://www.googleapis.com/auth/gmail.send",
          "https://www.googleapis.com/auth/gmail.readonly"]
APP_HEADER = "X-Renewal-Prototype"     # marks the app's own sent mail, so polls skip it
FIRST_KINDS = ("notice", "welcome")    # the email that decides a case's channel
ROLE = {"insurer": "insurer", "escalation": "staff"}   # kind -> banner role (else client)
POLL_QUERY = "in:inbox newer_than:30d"
POLL_MAX = 200
MAX_BODY = 4000
RETRY_SECONDS = 60                     # how often to retry a broken connection

_factory = None                        # tests: a function returning a fake Gmail service
_service = None
_state = {"status": "off", "account": None, "error": None, "checked_at": 0.0,
          "last_poll_at": None, "last_poll_summary": None}
_noted = set()                         # fallback reasons already noted in this run
_run = {"gmail_sent": 0, "mock_fallback": 0}


class NotConfigured(Exception):
    pass


class NeedsReauth(Exception):
    pass


class SandboxViolation(Exception):
    pass


# ---------------------------------------------------------------- settings

def _env(name, default=""):
    return (os.getenv(name) or default).strip()


def _int_env(name, default):
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def mode():
    return "gmail" if _env("EMAIL_MODE").lower() == "gmail" else "mock"


def _path(name, default):
    p = Path(_env(name, default))
    return p if p.is_absolute() else db.BASE_DIR / p


def credentials_file():
    return _path("GMAIL_CREDENTIALS_FILE", r"secrets\gmail_credentials.json")


def token_file():
    return _path("GMAIL_TOKEN_FILE", r"secrets\gmail_token.json")


def poll_seconds():
    return max(0, _int_env("GMAIL_POLL_SECONDS", 60))


def sends_cap():
    return max(0, _int_env("GMAIL_MAX_SENDS_PER_DAY", 100))


def live_cases_cap():
    return int(db.cfg("gmail_daily_live_cases") or 0)


def _real_now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _real_today():
    return datetime.now().strftime("%Y-%m-%d")


# ---------------------------------------------------------------- connection

def set_service_factory(factory):
    """TEST ONLY: use factory() instead of the real Gmail API. None restores the real one."""
    global _factory
    _factory = factory


def _real_service():
    """Build the Gmail API client from the saved token. Refreshes it when it has expired."""
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    path = token_file()
    if not path.exists():
        hint = "" if credentials_file().exists() else f" (and put the OAuth client file at {credentials_file()})"
        raise NotConfigured(f"No Gmail token at {path}. Run: .venv\\Scripts\\python -m app.gmail_auth{hint}")
    try:
        creds = Credentials.from_authorized_user_file(str(path), SCOPES)
    except ValueError:
        raise NotConfigured(f"The token file {path} is not valid. Run the auth command again.")
    if not creds.valid:
        if not (creds.expired and creds.refresh_token):
            raise NeedsReauth("The saved token cannot be refreshed.")
        try:
            creds.refresh(Request())
        except RefreshError:
            raise NeedsReauth("Google refused to refresh the saved token (expired or revoked).")
        path.write_text(creds.to_json(), encoding="utf-8")
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def _is_refresh_error(e):
    from google.auth.exceptions import RefreshError
    return isinstance(e, (RefreshError, NeedsReauth))


def connect(any_mode=False):
    """(Re)connect to Gmail and update the status. Never raises. Returns True when connected.
    any_mode=True connects even when EMAIL_MODE is mock (the auth command uses it)."""
    global _service
    _state["checked_at"] = time.monotonic()
    _service = None
    _state["account"] = None
    if mode() != "gmail" and not any_mode:
        _state.update(status="off", error=None)
        return False
    try:
        service = _factory() if _factory else _real_service()
        account = service.users().getProfile(userId="me").execute()["emailAddress"]
    except NotConfigured as e:
        _state.update(status="not_configured", error=str(e))
    except Exception as e:
        if _is_refresh_error(e):
            _state.update(status="needs_reauth", error=_reauth_message(e))
        else:
            _state.update(status="error", error=_short(e))
    else:
        _service = service
        _state.update(status="ok", account=account, error=None)
        return True
    return False


def connect_for_cli():
    return connect(any_mode=True)


def account():
    return _state["account"]


def status_error():
    return _state["error"] or _state["status"]


def _reauth_message(e):
    return (f"{_short(e)} Run: .venv\\Scripts\\python -m app.gmail_auth" if isinstance(e, NeedsReauth)
            else "Google refused the saved token. Run: .venv\\Scripts\\python -m app.gmail_auth")


_NETWORK_ERROR_NAMES = {"TransportError", "ConnectionError", "ConnectTimeout", "ReadTimeout", "Timeout",
                        "NameResolutionError", "MaxRetryError", "NewConnectionError",
                        "ServerNotFoundError", "gaierror", "timeout", "TimeoutError"}


def is_network_error(e):
    """True when Google could not be reached (no internet, DNS failure, timeout)."""
    seen = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if type(e).__name__ in _NETWORK_ERROR_NAMES or isinstance(e, (ConnectionError, TimeoutError)):
            return True
        e = e.__cause__ or e.__context__
    return False


def _short(e):
    if is_network_error(e):
        return (f"Cannot reach Google (no internet or a DNS problem). Emails stay in the mock inbox. "
                f"The app tries again in {RETRY_SECONDS} seconds.")
    return f"{type(e).__name__}: {str(e)[:200]}"


short_error = _short


def working():
    return mode() == "gmail" and _state["status"] == "ok" and _service is not None


def ready():
    """working(), after a retry if the last connection attempt failed a while ago."""
    if mode() != "gmail":
        if _state["status"] != "off":
            connect()
        return False
    if not working() and time.monotonic() - _state["checked_at"] > RETRY_SECONDS:
        connect()
    return working()


def _api_failed(e):
    """Record a failed API call. A refresh failure means the user must sign in again."""
    global _service
    if _is_refresh_error(e):
        _service = None
        _state.update(status="needs_reauth", error=_reauth_message(e), checked_at=time.monotonic())


def sandbox_to():
    """The only address Gmail mail may go to (without a +tag)."""
    raw = _env("GMAIL_SANDBOX_TO") or _state["account"] or ""
    return _bare(raw) if raw else None


def _bare(address):
    local, _, domain = parseaddr(address)[1].strip().lower().partition("@")
    return f"{local.split('+')[0]}@{domain}" if domain else ""


def plus_address(case_id):
    local, _, domain = sandbox_to().partition("@")
    return f"{local}+{case_id.lower()}@{domain}"


# ---------------------------------------------------------------- counts and status

def live_cases_today():
    return db.one("SELECT COUNT(*) AS n FROM RenewalCase WHERE email_channel='gmail' "
                  "AND gmail_live_at LIKE ?", (_real_today() + "%",))["n"]


def sends_today():
    return db.one("SELECT COUNT(*) AS n FROM GmailSeen WHERE kind='sent' AND seen_at LIKE ?",
                  (_real_today() + "%",))["n"]


def status():
    """Everything the dashboard shows about email. No secrets."""
    return {"mode": mode(), "working": working(), "state": _state["status"],
            "account": _state["account"], "sandbox_to": sandbox_to() if mode() == "gmail" else None,
            "error": _state["error"], "live_cases_today": live_cases_today(),
            "live_cases_cap": live_cases_cap(), "sends_today": sends_today(), "sends_cap": sends_cap(),
            "last_poll_at": _state["last_poll_at"], "last_poll_summary": _state["last_poll_summary"],
            "poll_seconds": poll_seconds()}


# ---------------------------------------------------------------- outbound

def begin_run():
    """Start a run: fallback notes are written once per run, not once per email."""
    _noted.clear()
    _run.update(gmail_sent=0, mock_fallback=0)


def run_counts():
    return dict(_run)


def _note_fallback(reason, case_id=None):
    _run["mock_fallback"] += 1
    if reason in _noted:
        return
    _noted.add(reason)
    db.audit("Gmail not used: email kept as mock", case_id,
             detail=f"{reason}. Emails in this run stay in the mock inbox.")


def _gmail_wanted(case_id, kind):
    """True if this email should go via Gmail. A live case: always. Otherwise only its first
    email (notice or welcome), and only while today's live-case cap is not reached."""
    rc = db.one("SELECT email_channel FROM RenewalCase WHERE id=?", (case_id,)) if case_id else None
    if not rc:
        return False
    live = rc["email_channel"] == "gmail"
    first = not live and kind in FIRST_KINDS and not db.one(
        "SELECT 1 AS ok FROM EmailMessage WHERE case_id=? AND direction='out'", (case_id,))
    if not (live or first):
        return False
    if not ready():
        _note_fallback(f"Gmail is not working ({_state['status']}: {_state['error'] or '-'})")
        return False
    return live or live_cases_today() < live_cases_cap()


def send(case_id, direction, sender, recipient, subject, body, kind):
    """Log one outbound email ('out' or 'internal'). For a Gmail case, also send it via Gmail
    to the sandbox address. Returns the EmailMessage id. Never raises because of Gmail."""
    sent = None
    if mode() == "gmail" and _gmail_wanted(case_id, kind):
        if sends_today() >= sends_cap():
            _note_fallback(f"Daily Gmail send limit reached ({sends_cap()}, GMAIL_MAX_SENDS_PER_DAY)")
        else:
            try:
                sent = _gmail_send(case_id, recipient, subject, body, ROLE.get(kind, "client"))
            except SandboxViolation as e:
                _note_fallback(f"Sandbox check failed, nothing sent: {e}", case_id)
            except Exception as e:
                _api_failed(e)
                _note_fallback(f"Gmail send failed ({_short(e)})", case_id)
    if not sent:
        return db.log_email(case_id, direction, sender, recipient, subject, body)
    _run["gmail_sent"] += 1
    if not db.one("SELECT 1 AS ok FROM RenewalCase WHERE id=? AND email_channel='gmail'", (case_id,)):
        db.x("UPDATE RenewalCase SET email_channel='gmail', gmail_live_at=? WHERE id=?",
             (_real_now(), case_id))
        db.audit("Case is live on Gmail", case_id,
                 detail=f"emails for this case go to the sandbox inbox {sandbox_to()}")
    return db.log_email(case_id, direction, sender, recipient, subject, body, channel="gmail",
                        gmail_message_id=sent["id"], gmail_thread_id=sent["threadId"],
                        delivered_to=sent["to"])


def _last_gmail(case_id):
    """The newest Gmail message of a case (sent or received), for threading."""
    row = db.one("SELECT gmail_message_id, gmail_thread_id FROM EmailMessage WHERE case_id=? "
                 "AND gmail_thread_id IS NOT NULL ORDER BY id DESC LIMIT 1", (case_id,))
    if not row:
        return None, None
    seen = db.one("SELECT rfc_message_id FROM GmailSeen WHERE gmail_message_id=?", (row["gmail_message_id"],))
    return row["gmail_thread_id"], (seen or {}).get("rfc_message_id")


def build_message(case_id, intended, subject, body, role):
    """The MIME message that goes to Gmail: sandbox To, banner, [RC-...] subject."""
    to = plus_address(case_id)
    msg = EmailMessage()
    msg["From"] = _state["account"] or sandbox_to()
    msg["To"] = to
    msg["Reply-To"] = to
    msg["Subject"] = f"[{case_id}] {subject}"
    msg["Message-ID"] = make_msgid(domain="renewal-prototype.invalid")
    msg[APP_HEADER] = case_id
    # The stored template says "Nothing was sent"; that is false for the Gmail copy.
    body = body.replace("(This is a sandbox email. Nothing was sent.)",
                        "(Sandbox copy: sent to the test inbox only, not to the real recipient.)")
    msg.set_content(f"[SANDBOX] Intended for: {intended or '(no address)'} ({role})\n\n{body}")
    return msg


def check_sandbox(msg):
    """Hard check right before the API call: one To address, and it is the sandbox address."""
    to = [a for _, a in getaddresses(msg.get_all("To", []))]
    if msg.get_all("Cc") or msg.get_all("Bcc"):
        raise SandboxViolation("Cc or Bcc is not allowed")
    if len(to) != 1 or not sandbox_to() or _bare(to[0]) != sandbox_to():
        raise SandboxViolation(f"To {to} is not the sandbox address")
    return to[0]


def _gmail_send(case_id, intended, subject, body, role):
    msg = build_message(case_id, intended, subject, body, role)
    thread_id, last_rfc = _last_gmail(case_id)
    if last_rfc:
        msg["In-Reply-To"] = last_rfc
        msg["References"] = last_rfc
    to = check_sandbox(msg)
    payload = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
    if thread_id:
        payload["threadId"] = thread_id
    result = _service.users().messages().send(userId="me", body=payload).execute()
    rfc = msg["Message-ID"]
    try:  # Gmail may replace our Message-ID; read back the real one for the next In-Reply-To
        meta = _service.users().messages().get(userId="me", id=result["id"], format="metadata",
                                               metadataHeaders=["Message-ID"]).execute()
        rfc = _header(meta.get("payload", {}), "Message-ID") or rfc
    except Exception:
        pass
    _remember(result["id"], result.get("threadId"), case_id, "sent", rfc=rfc, subject=msg["Subject"])
    return {"id": result["id"], "threadId": result.get("threadId"), "to": to}


def _remember(gmail_id, thread_id, case_id, kind, rfc=None, sender=None, subject=None):
    db.x("INSERT OR IGNORE INTO GmailSeen(gmail_message_id,gmail_thread_id,case_id,kind,rfc_message_id,"
         "sender,subject,seen_at) VALUES(?,?,?,?,?,?,?,?)",
         (gmail_id, thread_id, case_id, kind, rfc, sender, subject, _real_now()))


def send_test_email():
    """For `python -m app.gmail_auth test`: one email to the sandbox address. Returns the To.
    Call connect_for_cli() first."""
    msg = EmailMessage()
    msg["From"] = _state["account"]
    msg["To"] = sandbox_to()
    msg["Subject"] = "[SANDBOX] Gmail connection test from the renewal prototype"
    msg[APP_HEADER] = "test"
    msg.set_content("This is a test email from the renewal prototype. You can delete it.")
    to = check_sandbox(msg)
    _service.users().messages().send(
        userId="me", body={"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}).execute()
    return to


def newest_subjects(n=3):
    resp = _service.users().messages().list(userId="me", q="in:inbox", maxResults=n).execute()
    out = []
    for m in resp.get("messages", [])[:n]:
        meta = _service.users().messages().get(userId="me", id=m["id"], format="metadata",
                                               metadataHeaders=["Subject"]).execute()
        out.append(_header(meta.get("payload", {}), "Subject") or "(no subject)")
    return out


# ---------------------------------------------------------------- inbound

def _header(payload, name):
    for h in payload.get("headers", []):
        if h.get("name", "").lower() == name.lower():
            return h.get("value", "")
    return None


def _decode(data):
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _walk(part, mime):
    """First body of the given MIME type, depth first; attachments are skipped."""
    if part.get("mimeType") == mime and not part.get("filename") and part.get("body", {}).get("data"):
        return _decode(part["body"]["data"])
    for sub in part.get("parts", []) or []:
        found = _walk(sub, mime)
        if found is not None:
            return found
    return None


def _html_to_text(text):
    text = re.sub(r"(?is)<(script|style).*?</\1>", "", text)
    text = re.sub(r"(?is)<blockquote.*?</blockquote>", "", text)   # Gmail's quoted history
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
    return html.unescape(re.sub(r"<[^>]+>", "", text))


QUOTE_START = [
    re.compile(r"^\s*On\b.*\bwrote:\s*$", re.I),        # English: On <date> ... wrote:
    re.compile(r"^\s*Pada\b.*\bmenulis:\s*$", re.I),    # Malay: Pada <date> ... menulis:
    re.compile(r"^\s*-{2,}\s*Original Message\s*-{2,}", re.I),
]


def strip_quoted(text):
    """Drop quoted history: '>' lines and everything from an 'On ... wrote:' line onward."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    kept = []
    for i, line in enumerate(lines):
        two = line + " " + (lines[i + 1] if i + 1 < len(lines) else "")   # Gmail wraps this line
        if any(p.match(line) for p in QUOTE_START) or (
                re.match(r"^\s*(On|Pada)\b", line) and any(p.match(two) for p in QUOTE_START[:2])):
            break
        if line.lstrip().startswith(">"):
            continue
        kept.append(line)
    return "\n".join(kept).strip()[:MAX_BODY]


def message_text(payload):
    text = _walk(payload, "text/plain")
    if text is None:
        raw_html = _walk(payload, "text/html")
        text = _html_to_text(raw_html) if raw_html is not None else ""
    return strip_quoted(text)


def _seen(gmail_id):
    return db.one("SELECT 1 AS ok FROM GmailSeen WHERE gmail_message_id=? UNION ALL "
                  "SELECT 1 FROM EmailMessage WHERE gmail_message_id=? LIMIT 1", (gmail_id, gmail_id))


TAG = re.compile(r"\[(RC-\d{5,})\]", re.I)
PLUS_TAG = re.compile(r"\+(rc-\d{5,})@", re.I)


def match_case(thread_id, subject, to):
    """Return (case_id or None, how). Thread first, then [RC-...] in the subject, then +rc- in To.
    A thread the app once sent in but no longer has (demo reset) is never matched by subject."""
    if thread_id:
        row = db.one("SELECT case_id FROM EmailMessage WHERE gmail_thread_id=? AND case_id IS NOT NULL "
                     "ORDER BY id DESC LIMIT 1", (thread_id,))
        if row:
            return row["case_id"], "thread"
        if db.one("SELECT 1 AS ok FROM GmailSeen WHERE gmail_thread_id=? AND kind='sent'", (thread_id,)):
            return None, "stale"
    for pattern, text in ((TAG, subject or ""), (PLUS_TAG, to or "")):
        m = pattern.search(text)
        if m and db.one("SELECT 1 AS ok FROM RenewalCase WHERE id=?", (m.group(1).upper(),)):
            return m.group(1).upper(), "subject" if pattern is TAG else "address"
    return None, None


def _list_inbox():
    ids, token = [], None
    while len(ids) < POLL_MAX:
        resp = _service.users().messages().list(userId="me", q=POLL_QUERY, pageToken=token,
                                                maxResults=min(100, POLL_MAX - len(ids))).execute()
        ids += resp.get("messages", []) or []
        token = resp.get("nextPageToken")
        if not token:
            break
    return ids[:POLL_MAX]


def poll_inbox():
    """Read new inbox messages and route replies. Raises RuntimeError if Gmail is not working."""
    from . import workflow
    with workflow.WRITE_LOCK:   # never overlaps another poll or a pipeline run
        begin_run()
        if not ready():
            raise RuntimeError(f"Gmail is not working ({_state['status']}): {_state['error'] or 'EMAIL_MODE is mock'}")
        summary = {"checked": 0, "matched": 0, "classified": 0, "not_waiting": 0, "unmatched": 0,
                   "errors": 0, "items": []}
        try:
            listed = _list_inbox()
        except Exception as e:
            _api_failed(e)
            summary.update(errors=1, error=_short(e))
            return _finish(summary)
        for ref in reversed(listed):    # oldest first, so replies are handled in order
            if _seen(ref["id"]):
                continue
            summary["checked"] += 1
            try:
                item = _handle(workflow, _service.users().messages().get(
                    userId="me", id=ref["id"], format="full").execute())
            except Exception as e:
                _api_failed(e)
                summary["errors"] += 1
                summary["items"].append({"gmail_id": ref["id"], "case_id": None, "result": "error",
                                         "error": _short(e)})
                if _is_refresh_error(e):   # every next call would fail too
                    break
                _remember(ref["id"], ref.get("threadId"), None, "error")   # do not retry it forever
                db.audit("Gmail message could not be processed", detail=f"{ref['id']}: {_short(e)}")
                continue
            summary["items"].append(item)
            result = item["result"]
            if result in ("classified", "not_waiting"):
                summary["matched"] += 1
                summary[result] += 1
            elif result == "unmatched":
                summary["unmatched"] += 1
        if summary["checked"]:
            db.audit("Gmail inbox checked", detail=", ".join(
                f"{summary[k]} {k}" for k in ("checked", "matched", "classified", "not_waiting",
                                              "unmatched", "errors")))
        return _finish(summary)


def _finish(summary):
    _state["last_poll_at"] = _real_now()
    _state["last_poll_summary"] = {k: v for k, v in summary.items() if k != "items"}
    return summary


def _handle(workflow, msg):
    payload = msg.get("payload", {})
    gid, thread = msg["id"], msg.get("threadId")
    sender, subject = _header(payload, "From") or "", _header(payload, "Subject") or ""
    to = _header(payload, "To") or ""
    rfc = _header(payload, "Message-ID")
    if _header(payload, APP_HEADER) is not None:   # the app's own mail (also after a demo reset)
        _remember(gid, thread, None, "own", rfc=rfc, subject=subject)
        return {"gmail_id": gid, "case_id": None, "result": "own"}
    case_id, how = match_case(thread, subject, to)
    if not case_id:
        _remember(gid, thread, None, "stale" if how == "stale" else "unmatched", rfc=rfc,
                  sender=sender, subject=subject)
        db.audit("Unmatched inbound email", detail=f"from {sender or '-'}, subject: {subject or '-'}"
                 + (" (thread from before a demo reset)" if how == "stale" else ""))
        return {"gmail_id": gid, "case_id": None, "result": "unmatched"}
    text = message_text(payload) or "(empty reply)"
    rc = db.one("SELECT status FROM RenewalCase WHERE id=?", (case_id,))
    gmail = {"gmail_message_id": gid, "gmail_thread_id": thread, "subject": subject, "delivered_to": to}
    if workflow.is_waiting(rc):
        _remember(gid, thread, case_id, "reply", rfc=rfc, sender=sender, subject=subject)
        workflow.receive_reply(case_id, text, **gmail)
        after = db.one("SELECT status, intent FROM RenewalCase WHERE id=?", (case_id,))
        return {"gmail_id": gid, "case_id": case_id, "result": "classified", "matched_by": how,
                "intent": after["intent"], "status": after["status"]}
    _remember(gid, thread, case_id, "not_waiting", rfc=rfc, sender=sender, subject=subject)
    ctx = db.case_context(case_id)
    with db.transaction():
        db.log_email(case_id, "in", ctx["client_email"], workflow.AGENCY_EMAIL, subject, text,
                     channel="gmail", gmail_message_id=gid, gmail_thread_id=thread, delivered_to=to)
        db.audit("Reply received, case not waiting for a reply", case_id,
                 detail=f"status {rc['status']}; via Gmail, not classified")
    return {"gmail_id": gid, "case_id": case_id, "result": "not_waiting", "matched_by": how,
            "status": rc["status"]}


# ---------------------------------------------------------------- background poller

_stop = threading.Event()
_thread = None


def start_poller():
    """Poll every GMAIL_POLL_SECONDS while Gmail works. Called from the app's startup only."""
    global _thread
    seconds = poll_seconds()
    if not seconds or not working() or (_thread and _thread.is_alive()):
        return False
    _stop.clear()

    def loop():
        while not _stop.wait(seconds):
            try:
                if ready():
                    poll_inbox()
            except Exception as e:   # a poll problem must never kill the server
                _state["last_poll_summary"] = {"errors": 1, "error": _short(e)}

    _thread = threading.Thread(target=loop, name="gmail-poller", daemon=True)
    _thread.start()
    return True


def stop_poller(timeout=5):
    _stop.set()
    if _thread:
        _thread.join(timeout)
