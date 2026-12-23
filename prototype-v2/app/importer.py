"""Import the anonymised policy file (TEST DATA.xlsx) into the database.

One row = one SolarPro(R) policy due for renewal. Only the columns in COLUMNS are read; every
other column (including all the blank personal columns) is skipped. Contacts are blank in the
file, so clients are generated here: fake Malaysian names, @client.test emails, fake phones,
addresses built from the policy's state. A fixed random seed keeps them the same every import.

Messy rows are kept and given data flags (see FLAGS); they never stop the import.
"""
import os
import random
import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import openpyxl

from . import db

# file column -> what we use it for
COLUMNS = {
    "current_policy_no": "source policy number",
    "insurer_string": "insurer code",
    "poi_start_date": "start date",
    "poi_end_date": "end date",
    "period_of_insurance": "period text",
    "risk_state_string": "risk state",
    "system_capacity_kwp": "system capacity (kWp)",
    "plan": "plan 1-9",
    "gross_premium": "gross premium",
    "service_tax": "service tax",
    "stamp_duty": "stamp duty",
    "total_payable_not_rounded": "total payable",
    "quoted_premium": "premium shown to client",
    "reason_for_lost_premium": "source note (ignored by the agent)",
}
REQUIRED_COLUMNS = ["current_policy_no", "insurer_string", "poi_end_date"]

FLAGS = {
    "placeholder_policy_no": "Policy number not issued yet (placeholder such as TMI, AGIC, HOLD)",
    "duplicate_policy_no": "Same policy number appears on more than one row",
    "bad_end_date": "End date missing or impossible; kept out of scanning",
    "missing_plan": "Plan is blank",
    "missing_state": "Risk state is blank (client address uses a random state)",
    "missing_premium": "Quoted premium is blank",
}

SEED = 20261116
NO_EMAIL_RATE = 0.01
NO_EMAIL_IN_WINDOW = 4   # clients with no email whose policy is in the live scan window


def data_file():
    raw = os.getenv("DATA_FILE") or r"..\TEST DATA.xlsx"
    path = Path(raw)
    return path if path.is_absolute() else (db.BASE_DIR / path).resolve()


# ---------------------------------------------------------------- value cleaning

def to_date(v):
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)):  # Excel serial date
        return date(1899, 12, 30) + timedelta(days=int(v))
    try:
        return datetime.strptime(str(v).strip(), "%d/%m/%Y").date()
    except ValueError:
        return None


def money(v):
    try:
        return round(float(v), 2) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def capacity(v):
    """System capacity in kWp. Some cells are text like '12.9KWP'."""
    if v in (None, ""):
        return None
    m = re.search(r"\d+(\.\d+)?", str(v))
    return round(float(m.group(0)), 2) if m else None


def is_placeholder(policy_no):
    """Real numbers look like GAS-G1234567-WB-AGY-25 or 25AKG1234567-00 (4+ digits)."""
    return not re.search(r"\d{4}", policy_no or "")


def policy_flags(policy_no, start, end, plan, state, premium, duplicate=False):
    """Data flags for one policy (dates as date objects). Used by the import and by staff edits.
    `duplicate` = another policy has the same real (non-placeholder) number."""
    fl = []
    if is_placeholder(policy_no):
        fl.append("placeholder_policy_no")
    elif duplicate:
        fl.append("duplicate_policy_no")
    if not end or (start and (end <= start or end.year > start.year + 2)):
        fl.append("bad_end_date")
    if plan is None:
        fl.append("missing_plan")
    if not state:
        fl.append("missing_state")
    if premium is None:
        fl.append("missing_premium")
    return fl


# ---------------------------------------------------------------- synthetic people

MALAY_M = ["Ahmad", "Mohd Faris", "Muhammad Hafiz", "Zulkifli", "Azman", "Khairul Anuar", "Nazri",
           "Rizal", "Syafiq", "Amirul", "Hakim", "Firdaus", "Faizal", "Roslan", "Shahrul",
           "Iskandar", "Badrul", "Kamarul", "Azlan", "Hairul"]
MALAY_F = ["Siti Norhaliza", "Nurul Izzah", "Aminah", "Nur Aisyah", "Farah", "Zarina", "Noraini",
           "Rohana", "Salmah", "Syazwani", "Hidayah", "Nabilah", "Fatimah", "Haslinda", "Suraya"]
MALAY_FATHER = ["Razak", "Yusof", "Hamid", "Osman", "Kamal", "Hassan", "Ismail", "Abdullah",
                "Ibrahim", "Ahmad", "Rahman", "Salleh", "Mohamad", "Aziz", "Jamal", "Hashim",
                "Omar", "Zakaria", "Mansor", "Latif"]
CHINESE_SURNAME = ["Tan", "Lim", "Lee", "Wong", "Ng", "Chong", "Chan", "Ong", "Teh", "Goh", "Yap",
                   "Low", "Cheah", "Khoo", "Lau", "Chin", "Foo", "Ho", "Koh", "Liew"]
CHINESE_GIVEN = ["Wei Liang", "Mei Ling", "Kok Keong", "Siew Ling", "Jia Hui", "Chee Keong",
                 "Boon Huat", "Hui Min", "Kah Wai", "Yee Ling", "Soon Teck", "Li Ting", "Chin Hock",
                 "Pei Shan", "Jun Hao", "Wai Kit", "Shu Fen", "Kian Seng"]
INDIAN_M = ["Ravi", "Suresh", "Ganesan", "Rajesh", "Arun", "Vijay", "Muthu", "Prakash", "Selvam",
            "Kumaran"]
INDIAN_F = ["Kavitha", "Priya", "Lakshmi", "Devi", "Anita", "Malathi", "Shanti", "Revathi",
            "Vasanthi", "Sangeetha"]
INDIAN_FATHER = ["Subramaniam", "Chandran", "Rajendran", "Krishnan", "Muniandy", "Pillai", "Nair",
                 "Ramasamy", "Arumugam", "Govindasamy", "Maniam", "Perumal"]

TOWNS = {
    "Selangor": [("Shah Alam", "40000"), ("Petaling Jaya", "46000"), ("Klang", "41000"),
                 ("Subang Jaya", "47500"), ("Kajang", "43000"), ("Puchong", "47100")],
    "Penang": [("George Town", "10000"), ("Bayan Lepas", "11900"), ("Butterworth", "12000"),
               ("Bukit Mertajam", "14000")],
    "Kuala Lumpur": [("Cheras", "56000"), ("Setapak", "53000"), ("Bangsar", "59100"),
                     ("Kepong", "52100")],
    "Johor": [("Johor Bahru", "80000"), ("Batu Pahat", "83000"), ("Muar", "84000"),
              ("Kluang", "86000")],
    "Pahang": [("Kuantan", "25000"), ("Temerloh", "28000"), ("Bentong", "28700")],
    "Perak": [("Ipoh", "30000"), ("Taiping", "34000"), ("Teluk Intan", "36000")],
    "Kedah": [("Alor Setar", "05000"), ("Sungai Petani", "08000"), ("Kulim", "09000")],
    "Melaka": [("Melaka", "75000"), ("Ayer Keroh", "75450")],
    "Negeri Sembilan": [("Seremban", "70000"), ("Nilai", "71800"), ("Port Dickson", "71000")],
    "Putrajaya": [("Putrajaya", "62000")],
    "Terengganu": [("Kuala Terengganu", "20000"), ("Kemaman", "24000")],
    "Kelantan": [("Kota Bharu", "15000"), ("Pasir Mas", "17000")],
}
STATES = list(TOWNS)
STREETS = ["Jalan Melati", "Jalan Mawar", "Jalan Kenanga", "Jalan Cempaka", "Jalan Bunga Raya",
           "Jalan Teratai", "Jalan Dahlia", "Jalan Anggerik", "Jalan Delima", "Jalan Permata",
           "Jalan Mutiara", "Jalan Seri Indah"]
TAMAN = ["Taman Desa", "Taman Sri Muda", "Taman Harmoni", "Taman Bukit Indah", "Taman Seri Putra",
         "Taman Mewah", "Taman Sentosa", "Taman Bayu"]


def fake_person(rng):
    """Return (full name, email local part) with a Malay, Chinese or Indian style name."""
    roll = rng.random()
    if roll < 0.55:
        male = rng.random() < 0.5
        first = rng.choice(MALAY_M if male else MALAY_F)
        father = rng.choice(MALAY_FATHER)
        return f"{first} {'bin' if male else 'binti'} {father}", f"{first.split()[0]}.{father}"
    if roll < 0.85:
        sur, given = rng.choice(CHINESE_SURNAME), rng.choice(CHINESE_GIVEN)
        return f"{sur} {given}", f"{given.replace(' ', '')}.{sur}"
    male = rng.random() < 0.5
    first = rng.choice(INDIAN_M if male else INDIAN_F)
    father = rng.choice(INDIAN_FATHER)
    return f"{first} {'a/l' if male else 'a/p'} {father}", f"{first}.{father}"


def fake_phone(rng):
    return f"01{rng.choice('2346789')}-{rng.randint(100, 999)} {rng.randint(1000, 9999)}"


def fake_address(rng, state):
    town, postcode = rng.choice(TOWNS.get(state) or [(state, "50000")])
    return (f"No {rng.randint(1, 120)}, {rng.choice(STREETS)} {rng.randint(1, 12)}/"
            f"{rng.randint(1, 9)}, {rng.choice(TAMAN)}, {postcode} {town}, {state}")


def group_sizes(n_policies, rng):
    """Split policies into clients: most own 1, some 2 or 3 (about 3,000 clients for 3,624)."""
    n3 = round(n_policies * 0.024)
    n2 = round(n_policies * 0.124)
    n1 = max(n_policies - 2 * n2 - 3 * n3, 0)
    sizes = [1] * n1 + [2] * n2 + [3] * n3
    while sum(sizes) > n_policies:
        sizes.pop()
    sizes += [1] * (n_policies - sum(sizes))
    rng.shuffle(sizes)
    return sizes


# ---------------------------------------------------------------- import

def _read_rows(path):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb[wb.sheetnames[0]]
        rows = ws.iter_rows(values_only=True)
        header = [str(h).strip() if h is not None else "" for h in next(rows)]
        missing = [c for c in REQUIRED_COLUMNS if c not in header]
        if missing:
            raise ValueError(f"required column(s) missing: {', '.join(missing)}")
        idx = {c: header.index(c) for c in COLUMNS if c in header}
        # Only the useful cells are kept; everything else in the row is dropped here.
        records = []
        for n, row in enumerate(rows, start=2):
            rec = {c: (row[i] if i < len(row) else None) for c, i in idx.items()}
            if all(v in (None, "") for v in rec.values()):
                continue
            rec["_row"] = n
            records.append(rec)
        skipped = [h for h in header if h and h not in idx]
        return ws.title, records, skipped, [c for c in COLUMNS if c not in idx]
    finally:
        wb.close()


def run_import(path=None):
    """Import the data file into an empty Policy/Client table. Returns the import report."""
    started = time.perf_counter()
    path = Path(path) if path else data_file()
    report = {"file": str(path), "ok": False, "error": None, "imported_at": db.stamp(),
              "rows_read": 0, "policies_imported": 0, "clients_created": 0,
              "flags": {k: 0 for k in FLAGS}, "flag_descriptions": FLAGS,
              "used_columns": list(COLUMNS), "skipped_columns": [], "missing_columns": [],
              "blank_rows_skipped": 0, "clients_without_email": 0,
              "clients_without_email_in_window": 0, "duration_ms": 0}
    if not path.exists():
        report["error"] = f"Data file not found: {path}. Set DATA_FILE in .env or put the file there."
        return _finish(report, started)
    try:
        sheet, records, skipped, missing_cols = _read_rows(path)
    except Exception as e:  # unreadable file: start anyway with an empty book
        report["error"] = f"Could not read {path.name}: {e}"
        return _finish(report, started)
    report.update(sheet=sheet, rows_read=len(records), skipped_columns=skipped,
                  missing_columns=missing_cols)

    rng = random.Random(SEED)
    today = db.today()
    window_end = today + timedelta(days=int(db.cfg("scan_window_days")))
    policy_type = sheet or "SolarPro(R)"

    # pass 1: clean values and flag rows
    counts = {}
    for r in records:
        no = str(r.get("current_policy_no") or "").strip()
        r["no"] = no
        if not is_placeholder(no):
            counts[no] = counts.get(no, 0) + 1
    policies = []
    for r in records:
        start, end = to_date(r.get("poi_start_date")), to_date(r.get("poi_end_date"))
        plan = r.get("plan")
        try:
            plan = int(plan) if plan not in (None, "") else None
        except (TypeError, ValueError):
            plan = None
        state = (str(r.get("risk_state_string") or "").strip()) or None
        premium = money(r.get("quoted_premium"))
        fl = policy_flags(r["no"], start, end, plan, state, premium,
                          duplicate=counts.get(r["no"], 0) > 1)
        for f in fl:
            report["flags"][f] += 1
        insurer = str(r.get("insurer_string") or "").strip().upper() or None
        note = str(r.get("reason_for_lost_premium") or "").strip() or None
        policies.append({
            "row": r["_row"], "no": r["no"] or None, "insurer": insurer, "plan": plan,
            "premium": premium, "gross": money(r.get("gross_premium")),
            "tax": money(r.get("service_tax")), "stamp": money(r.get("stamp_duty")),
            "total": money(r.get("total_payable_not_rounded")),
            "start": start.isoformat() if start else None, "end": end.isoformat() if end else None,
            "period": str(r.get("period_of_insurance") or "").strip() or None,
            "state": state, "kwp": capacity(r.get("system_capacity_kwp")), "note": note,
            "flags": ",".join(fl),
            "live": bool(end and "bad_end_date" not in fl and today <= end <= window_end),
        })

    # pass 2: group policies into synthetic clients
    order = list(range(len(policies)))
    rng.shuffle(order)
    groups, pos = [], 0
    for size in group_sizes(len(policies), rng):
        groups.append(sorted(order[pos:pos + size]))
        pos += size
    groups.sort(key=lambda g: g[0])

    pol_ids = db.next_ids("POL", len(policies))
    cli_ids = db.next_ids("CL", len(groups))
    emails_used = set()
    clients = []
    for cid, g in zip(cli_ids, groups):
        name, local = fake_person(rng)
        base = re.sub(r"[^a-z0-9.]", "", local.lower())
        email, k = f"{base}@client.test", 2
        while email in emails_used:
            email, k = f"{base}{k}@client.test", k + 1
        emails_used.add(email)
        state = policies[g[0]]["state"] or rng.choices(STATES, weights=_STATE_WEIGHTS)[0]
        clients.append({"id": cid, "name": name, "email": email, "phone": fake_phone(rng),
                        "address": fake_address(rng, state), "state": state, "group": g})

    # about 1% of clients get no email on purpose (shows the required-field guard),
    # with a few of them inside the live scan window
    target = max(1, round(len(clients) * NO_EMAIL_RATE))
    is_live = {c["id"]: any(policies[i]["live"] for i in c["group"]) for c in clients}
    live = [c for c in clients if is_live[c["id"]]]
    other = [c for c in clients if not is_live[c["id"]]]
    pick = rng.sample(live, min(NO_EMAIL_IN_WINDOW, len(live)))
    pick += rng.sample(other, min(target - len(pick), len(other)))
    for c in pick:
        c["email"] = None
    report["clients_without_email"] = len(pick)
    report["clients_without_email_in_window"] = sum(1 for c in pick if is_live[c["id"]])

    stamp = db.stamp()
    with db.transaction():
        db.xmany("INSERT INTO Client(id,name,email,phone,address,state,source,created_at) "
                 "VALUES(?,?,?,?,?,?,?,?)",
                 [(c["id"], c["name"], c["email"], c["phone"], c["address"], c["state"],
                   "synthetic", stamp) for c in clients])
        known = {r["id"] for r in db.q("SELECT id FROM Insurer")}
        for code in sorted({p["insurer"] for p in policies if p["insurer"]} - known):
            db.x("INSERT INTO Insurer VALUES(?,?,?,?)", (code, code, f"renewals@{code.lower()}.test", None))
        owner = {i: c["id"] for c in clients for i in c["group"]}
        db.xmany("""INSERT INTO Policy(id,source_policy_no,client_id,insurer_id,type,plan,premium,
                    gross_premium,service_tax,stamp_duty,total_payable,start_date,end_date,
                    period_text,state,capacity_kwp,source_note,data_flags,source_row,origin,created_at)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 [(pid, p["no"], owner[i], p["insurer"], policy_type, p["plan"], p["premium"],
                   p["gross"], p["tax"], p["stamp"], p["total"], p["start"], p["end"], p["period"],
                   p["state"], p["kwp"], p["note"], p["flags"], p["row"], "import", stamp)
                  for i, (pid, p) in enumerate(zip(pol_ids, policies))])
        report.update(ok=True, policies_imported=len(policies), clients_created=len(clients))
        db.audit("Data imported", detail=f"{len(policies)} policies, {len(clients)} synthetic "
                 f"clients from {path.name}; flags: "
                 + ", ".join(f"{k} {v}" for k, v in report["flags"].items() if v))
    return _finish(report, started)


# observed spread of risk_state_string in the file, used when a row has no state
_STATE_WEIGHTS = [641, 181, 153, 107, 68, 64, 42, 28, 27, 4, 4, 3]


def _finish(report, started):
    report["duration_ms"] = round((time.perf_counter() - started) * 1000)
    db.set_json("import_report", report)
    return report
