"""Staff edits of client and policy records, and adding a policy for an existing client.

Every request is checked in full first (ValueError with a readable message on the first bad
field), then written in one transaction with one Staff AuditLog row that lists each changed
field as `field: old -> new`. Policy data flags are recomputed with importer.policy_flags.

Adding a policy is a plain record add: no case and no email. The normal scan picks it up
when its end date enters the scan window.
"""
import re
from datetime import date

from . import db, importer
from .workflow import WRITE_LOCK

CLIENT_FIELDS = ["name", "email", "phone", "address", "state"]
POLICY_FIELDS = ["source_policy_no", "insurer_id", "plan", "premium", "gross_premium", "service_tax",
                 "stamp_duty", "total_payable", "start_date", "end_date", "state", "capacity_kwp",
                 "source_note"]
MONEY_FIELDS = ["premium", "gross_premium", "service_tax", "stamp_duty", "total_payable"]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ---------------------------------------------------------------- value checks

def _text(value, field, max_len, required=False):
    if value is None:
        value = ""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise ValueError(f"{field} must be text")
    value = str(value).strip()
    if required and not value:
        raise ValueError(f"{field} is required")
    if len(value) > max_len:
        raise ValueError(f"{field} must be {max_len} characters or fewer")
    return value or None


def _number(value, field, lo, hi, whole=False, nullable=True, lo_open=False):
    if value is None or value == "":
        if not nullable:
            raise ValueError(f"{field} is required")
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number")
    if number != number or number in (float("inf"), float("-inf")):
        raise ValueError(f"{field} must be a number")
    if whole:
        if not number.is_integer():
            raise ValueError(f"{field} must be a whole number")
        number = int(number)
    if number < lo or (lo_open and number == lo) or number > hi:
        raise ValueError(f"{field} must be {'more than' if lo_open else 'at least'} {lo} and at most {hi}")
    return number if whole else round(number, 2)


def _iso_date(value, field, nullable=True):
    if value is None or value == "":
        if not nullable:
            raise ValueError(f"{field} is required")
        return None
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        raise ValueError(f"{field} must be a date in YYYY-MM-DD form")
    try:
        return date.fromisoformat(value.strip()).isoformat()
    except ValueError:
        raise ValueError(f"{field} is not a real date")


def _state(value, field="state"):
    value = _text(value, field, 40)
    if value is not None and value not in importer.STATES:
        raise ValueError(f"{field} must be empty or one of: {', '.join(importer.STATES)}")
    return value


def _check_keys(body, allowed):
    if not isinstance(body, dict) or not body:
        raise ValueError("send at least one field")
    unknown = [k for k in body if k not in allowed]
    if unknown:
        raise ValueError(f"{', '.join(unknown)} cannot be edited here; allowed: {', '.join(allowed)}")


def _show(v):
    return "(blank)" if v is None or v == "" else str(v)


def _changes(old, new):
    """[(field, old, new)] for the fields whose value really changes."""
    return [(k, old.get(k), v) for k, v in new.items() if old.get(k) != v]


def _detail(changes):
    return "; ".join(f"{k}: {_show(a)} -> {_show(b)}" for k, a, b in changes)


def _actor(staff_id):
    s = db.one("SELECT * FROM Staff WHERE id=?", (staff_id,))
    return f"{s['name']} ({s['id']})"


# ---------------------------------------------------------------- clients

def clean_client(body):
    _check_keys(body, CLIENT_FIELDS)
    clean = {}
    for k, v in body.items():
        if k == "name":
            clean[k] = _text(v, "name", 120, required=True)
        elif k == "email":
            email = _text(v, "email", 254)
            if email is not None:
                email = email.lower()
                if not EMAIL_RE.match(email):
                    raise ValueError("email is not a valid address (or send it empty to clear it)")
            clean[k] = email
        elif k == "phone":
            clean[k] = _text(v, "phone", 40)
        elif k == "address":
            clean[k] = _text(v, "address", 300)
        elif k == "state":
            clean[k] = _state(v)
    return clean


def update_client(client_id, body, staff_id="ST-01"):
    """Returns the list of changes [{field, old, new}]. Raises LookupError / ValueError."""
    clean = clean_client(body)
    with WRITE_LOCK:
        old = db.one("SELECT * FROM Client WHERE id=?", (client_id,))
        if not old:
            raise LookupError(f"client {client_id} not found")
        changes = _changes(old, clean)
        if changes:
            with db.transaction():
                db.x(f"UPDATE Client SET {', '.join(f'{k}=?' for k, _, _ in changes)} WHERE id=?",
                     (*[v for _, _, v in changes], client_id))
                db.audit("Client updated", actor_type="Staff", actor_name=_actor(staff_id),
                         detail=f"{client_id}: {_detail(changes)}")
    return [{"field": k, "old": a, "new": b} for k, a, b in changes]


# ---------------------------------------------------------------- policies

def clean_policy(body, allowed=POLICY_FIELDS):
    _check_keys(body, allowed)
    clean = {}
    for k, v in body.items():
        if k == "client_id":
            clean[k] = _text(v, "client_id", 40, required=True)
        elif k == "source_policy_no":
            clean[k] = _text(v, "source_policy_no", 60)
        elif k == "insurer_id":
            ins = _text(v, "insurer_id", 20, required=True)
            if not db.one("SELECT 1 AS ok FROM Insurer WHERE id=?", (ins,)):
                raise ValueError(f"unknown insurer {ins!r}")
            clean[k] = ins
        elif k == "plan":
            clean[k] = _number(v, "plan", 1, 9, whole=True)
        elif k == "premium":
            clean[k] = _number(v, "premium", 0, 1_000_000, lo_open=True)
        elif k in MONEY_FIELDS:
            clean[k] = _number(v, k, 0, 1_000_000)
        elif k == "capacity_kwp":
            clean[k] = _number(v, "capacity_kwp", 0, 10_000, lo_open=True)
        elif k == "start_date":
            clean[k] = _iso_date(v, "start_date")
        elif k == "end_date":
            clean[k] = _iso_date(v, "end_date", nullable=False)
        elif k == "state":
            clean[k] = _state(v)
        elif k == "source_note":
            clean[k] = _text(v, "source_note", 500)
    return clean


def _check_dates(row):
    if row.get("start_date") and row.get("end_date") and row["end_date"] <= row["start_date"]:
        raise ValueError("end_date must be after start_date")


def _period_text(row):
    if row.get("start_date") and row.get("end_date"):
        s, e = date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"])
        return f"{s:%d/%m/%Y} - {e:%d/%m/%Y}"
    return row.get("period_text")


def flags_for(row):
    """Recompute a policy's data flags from its stored values (the importer's rules)."""
    no = row.get("source_policy_no")
    duplicate = bool(no) and not importer.is_placeholder(no) and db.one(
        "SELECT COUNT(*) AS n FROM Policy WHERE source_policy_no=? AND id != ?",
        (no, row.get("id") or ""))["n"] > 0
    to_d = lambda s: date.fromisoformat(s) if s else None  # noqa: E731
    return ",".join(importer.policy_flags(no, to_d(row.get("start_date")), to_d(row.get("end_date")),
                                          row.get("plan"), row.get("state"), row.get("premium"),
                                          duplicate=duplicate))


def _refresh_others(numbers, skip_id):
    """A changed policy number can make or end a duplicate on other policies: recompute those."""
    for no in {n for n in numbers if n}:
        for other in db.q("SELECT * FROM Policy WHERE source_policy_no=? AND id != ?", (no, skip_id)):
            new = flags_for(other)
            if new != (other["data_flags"] or ""):
                db.x("UPDATE Policy SET data_flags=? WHERE id=?", (new, other["id"]))
                db.audit("Data flags updated", policy_id=other["id"],
                         detail=f"data_flags: {_show(other['data_flags'])} -> {_show(new)} "
                                f"(policy number {no} changed on another policy)")


def update_policy(policy_id, body, staff_id="ST-01"):
    """Returns the list of changes [{field, old, new}], data_flags included when they change."""
    clean = clean_policy(body)
    with WRITE_LOCK:
        old = db.one("SELECT * FROM Policy WHERE id=?", (policy_id,))
        if not old:
            raise LookupError(f"policy {policy_id} not found")
        row = {**old, **clean}
        _check_dates(row)
        changes = _changes(old, clean)
        if not changes:
            return []
        if "start_date" in clean or "end_date" in clean:
            row["period_text"] = _period_text(row)
        row["data_flags"] = flags_for(row)
        derived = _changes(old, {k: row[k] for k in ("period_text", "data_flags")})
        all_changes = changes + derived
        with db.transaction():
            db.x(f"UPDATE Policy SET {', '.join(f'{k}=?' for k, _, _ in all_changes)} WHERE id=?",
                 (*[v for _, _, v in all_changes], policy_id))
            db.audit("Policy updated", policy_id=policy_id, actor_type="Staff", actor_name=_actor(staff_id),
                     detail=_detail(all_changes))
            if "source_policy_no" in clean:
                _refresh_others([old["source_policy_no"], row["source_policy_no"]], policy_id)
    return [{"field": k, "old": a, "new": b} for k, a, b in all_changes]


def add_policy(body, staff_id="ST-01"):
    """Add a policy for an existing client. Needs client_id, insurer_id, start_date and end_date."""
    clean = clean_policy(body, ["client_id"] + POLICY_FIELDS)
    for field in ("client_id", "insurer_id", "start_date", "end_date"):
        if not clean.get(field):
            raise ValueError(f"{field} is required")
    _check_dates(clean)
    with WRITE_LOCK:
        if not db.one("SELECT 1 AS ok FROM Client WHERE id=?", (clean["client_id"],)):
            raise ValueError(f"client {clean['client_id']} not found")
        pid = db.next_id("POL")
        row = {**{k: None for k in POLICY_FIELDS}, **clean, "id": pid}
        row.update(period_text=_period_text(row), type="SolarPro(R)", origin="manual",
                   created_at=db.stamp())
        row["data_flags"] = flags_for(row)
        cols = list(row)
        with db.transaction():
            db.x(f"INSERT INTO Policy({','.join(cols)}) VALUES({','.join('?' * len(cols))})",
                 tuple(row[c] for c in cols))
            db.audit("Policy added", policy_id=pid, actor_type="Staff", actor_name=_actor(staff_id),
                     detail=f"for client {clean['client_id']}: "
                            + _detail([(k, None, v) for k, v in row.items()
                                       if k in POLICY_FIELDS + ["data_flags"] and v not in (None, "")]))
            if row["source_policy_no"]:
                _refresh_others([row["source_policy_no"]], pid)
    return pid
