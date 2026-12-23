"""TEST ONLY: a fake Gmail API service (the subset mailer.py uses). No network.

It records every message the app sends, gives out message and thread ids, puts mail sent to
the account's own address in the inbox (like Gmail does), and lets a test add inbound mail.
Use it with mailer.set_service_factory(lambda: fake).
"""
import base64
import copy
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr


def _bare(address):
    local, _, domain = parseaddr(address)[1].lower().partition("@")
    return f"{local.split('+')[0]}@{domain}"


def _b64(text):
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode().rstrip("=")


def to_payload(msg):
    """email.message -> Gmail API `payload` (headers, mimeType, body.data, parts)."""
    part = {"mimeType": msg.get_content_type(), "filename": msg.get_filename() or "",
            "headers": [{"name": k, "value": str(v)} for k, v in msg.items()], "body": {}}
    if msg.is_multipart():
        part["parts"] = [to_payload(p) for p in msg.iter_parts()]
    else:
        part["body"] = {"data": _b64(msg.get_content())}
    return part


class _Call:
    def __init__(self, fake, fn):
        self.fake, self.fn = fake, fn

    def execute(self):
        self.fake.calls += 1
        if self.fake.fail:
            raise self.fake.fail
        return self.fn()


class _Messages:
    def __init__(self, fake):
        self.fake = fake

    def send(self, userId, body):
        return _Call(self.fake, lambda: self.fake._send(body))

    def list(self, userId, q="", maxResults=100, pageToken=None):
        return _Call(self.fake, lambda: self.fake._list(q, maxResults, pageToken))

    def get(self, userId, id, format="full", metadataHeaders=None):
        return _Call(self.fake, lambda: copy.deepcopy(self.fake.store[id]))


class _Users:
    def __init__(self, fake):
        self.fake = fake

    def getProfile(self, userId):
        return _Call(self.fake, lambda: {"emailAddress": self.fake.account})

    def messages(self):
        return _Messages(self.fake)


class FakeGmail:
    def __init__(self, account="renewals.demo@gmail.com"):
        self.account = account
        self.store = {}        # gmail id -> message resource
        self.order = []        # gmail ids, oldest first
        self.sent = []         # parsed messages the app sent
        self.sent_bodies = []  # the raw API bodies the app sent ({raw, threadId?})
        self.fail = None       # set to an exception to make every call raise it
        self.calls = 0
        self._n = 0

    def users(self):
        return _Users(self)

    # ---- what the API does
    def _new_id(self, prefix):
        self._n += 1
        return f"{prefix}{self._n:04d}"

    def _store(self, msg, thread_id, labels):
        gid = self._new_id("msg")
        self.store[gid] = {"id": gid, "threadId": thread_id or self._new_id("thr"), "labelIds": labels,
                           "payload": to_payload(msg)}
        self.order.append(gid)
        return self.store[gid]

    def _send(self, body):
        self.sent_bodies.append(body)
        raw = base64.urlsafe_b64decode(body["raw"] + "=" * (-len(body["raw"]) % 4))
        msg = message_from_bytes(raw, policy=policy.default)
        self.sent.append(msg)
        labels = ["SENT"] + (["INBOX"] if _bare(msg["To"]) == _bare(self.account) else [])
        res = self._store(msg, body.get("threadId"), labels)
        return {"id": res["id"], "threadId": res["threadId"], "labelIds": labels}

    def _list(self, q, max_results, page_token):
        ids = [i for i in reversed(self.order) if "INBOX" in self.store[i]["labelIds"]]
        start = int(page_token or 0)
        page = ids[start:start + max_results]
        out = {"messages": [{"id": i, "threadId": self.store[i]["threadId"]} for i in page],
               "resultSizeEstimate": len(ids)}
        if start + max_results < len(ids):
            out["nextPageToken"] = str(start + max_results)
        return out

    # ---- test helpers
    def deliver(self, subject, text=None, html=None, sender=None, to=None, thread_id=None,
                headers=None):
        """Put one inbound message in the inbox. Returns its gmail id."""
        msg = EmailMessage()
        msg["From"] = sender or self.account
        msg["To"] = to or self.account
        msg["Subject"] = subject
        msg["Message-ID"] = make_msgid(domain="mail.gmail.com")
        for k, v in (headers or {}).items():
            msg[k] = v
        if text is not None:
            msg.set_content(text)
            if html is not None:
                msg.add_alternative(html, subtype="html")
        else:
            msg.set_content(html or "", subtype="html")
        return self._store(msg, thread_id, ["INBOX", "UNREAD"])["id"]

    def last_sent_for(self, case_id):
        """(parsed message, gmail resource) of the newest mail the app sent for a case."""
        for gid in reversed(self.order):
            res = self.store[gid]
            if "SENT" in res["labelIds"]:
                headers = {h["name"]: h["value"] for h in res["payload"]["headers"]}
                if headers.get("X-Renewal-Prototype") == case_id:
                    return headers, res
        raise AssertionError(f"nothing sent for {case_id}")

    def reply(self, case_id, text, quote=True, same_thread=True, subject=None, sender=None):
        """Reply to the newest mail of a case like a person in the Gmail web UI would."""
        headers, res = self.last_sent_for(case_id)
        body = text
        if quote:
            body += (f"\n\nOn Wed, 18 Nov 2026 at 10:00, Renewals <{self.account}>\nwrote:\n"
                     "> Dear client, please reply to tell us if you want to renew.\n> Tak nak renew?\n")
        return self.deliver(subject or f"Re: {headers['Subject']}", text=body, sender=sender,
                            to=headers.get("Reply-To"),
                            thread_id=res["threadId"] if same_thread else None,
                            headers={"In-Reply-To": headers.get("Message-ID", "")})
