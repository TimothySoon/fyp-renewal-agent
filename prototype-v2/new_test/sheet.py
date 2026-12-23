"""The second test set: 60 replies written and labelled by people, used once on the locked rules.

Run from prototype-v2:
  .venv\\Scripts\\python new_test\\sheet.py make    writes new_test\\replies_to_fill.xlsx and locks app\\llm.py
  .venv\\Scripts\\python new_test\\sheet.py load    checks the filled sheet, writes data\\test_replies_new60.json
"""
import hashlib
import json
import random
import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SHEET, LOCK = HERE / "replies_to_fill.xlsx", HERE / "locked.json"
LANGS = {"English": "en", "Malay": "ms", "Chinese": "zh"}
LABELS = {
    "renewal_agreement": "Clearly agrees to renew. No change and no question.",
    "renewal_decline": "Clearly does not want to renew with this agency.",
    "special_case_change": "Wants something in the policy changed (address, plan, owner, insurer...), even if they also agree.",
    "special_case_query": "Asks a question, or the reply is unclear (for example, it only says the email arrived).",
    "renewal_defer": "Has not decided and needs more time. No change and no question.",
    "auto_reply": "An automatic message (away, on leave, mailbox full). Not an answer.",
}
# (what the writer should imagine, how many). The writer is told the situation, never the words.
SITUATIONS = [
    ("You want to renew. Nothing has changed.", 7),
    ("You want to renew, and you write a very short reply.", 3),
    ("You do not want to renew. Give a reason if you like.", 7),
    ("You do not want to renew, and you write a very short reply.", 3),
    ("You want to renew, but a detail in the policy must change. Pick any detail.", 6),
    ("You still want cover, but from a different insurance company.", 4),
    ("You have a question before you decide. Pick any question.", 6),
    ("You only let the agency know that you saw the email. You give no answer yet.", 4),
    ("You have not decided and you need more time.", 10),
    ("Your mailbox sends an automatic message because you are away, or cannot receive mail.", 10),
]
HOW_TO = [
    "What this is: 60 made-up client replies to a solar panel insurance renewal email.",
    "1. WRITERS use the sheet '1 Write'. Read the situation, then write the reply you would really send, in the language shown.",
    "    Use your own words. Mixing languages is fine. Do not use AI. Do not use real names, phone numbers, emails or policy numbers.",
    "2. LABELLER A uses '2 Label A'. LABELLER B uses '3 Label B'. Pick one label for each reply.",
    "    Do not look at '1 Write' or at the other person's labels. Do not talk about it until both are done.",
    "3. Use '4 Decide' last. Where A and B differ, talk about it and pick the final label there.",
    "Two or more writers is best. The labellers should not be the person who built the system.",
    "", "The six labels:"] + [f"    {k}: {v}" for k, v in LABELS.items()]


def llm_hash():
    return hashlib.sha256((ROOT / "app" / "llm.py").read_bytes()).hexdigest()


def kappa(a, b):
    """Cohen's kappa: agreement between two labellers beyond chance."""
    n = len(a)
    seen = sum(x == y for x, y in zip(a, b)) / n
    chance = sum(a.count(k) * b.count(k) for k in set(a) | set(b)) / n ** 2
    return 1.0 if chance == 1 else (seen - chance) / (1 - chance)


def make():
    if SHEET.exists():
        sys.exit(f"{SHEET} already exists. Move it first, so filled replies are not lost.")
    tasks = [s for s, n in SITUATIONS for _ in range(n)]
    rows = [(list(LANGS)[i % 3], s) for i, s in enumerate(tasks)]
    random.Random(2026).shuffle(rows)
    assert len(rows) == 60 and all(sum(r[0] == lang for r in rows) == 20 for lang in LANGS)

    wb = Workbook()
    wb.active.title = "Read me"
    for line in HOW_TO:
        wb.active.append([line])
    wb.active.column_dimensions["A"].width = 130

    def add(title, head, widths):
        ws = wb.create_sheet(title)
        ws.append(head)
        for c, w in zip(ws[1], widths):
            c.font, c.fill = Font(bold=True), PatternFill("solid", fgColor="DDDDDD")
            ws.column_dimensions[c.column_letter].width = w
        ws.freeze_panes = "A2"
        return ws
    write = add("1 Write", ["ID", "Language", "Situation", "Your reply"], [7, 11, 60, 80])
    labels = [add(t, ["ID", "Reply", "Label"], [7, 80, 24]) for t in ("2 Label A", "3 Label B")]
    decide = add("4 Decide", ["ID", "Reply", "Label A", "Label B", "Same?", "Final label (only if different)"],
                 [7, 80, 22, 22, 8, 32])
    for i, (lang, situation) in enumerate(rows, 2):
        rid = f"N{i - 1:02}"
        write.append([rid, lang, situation])
        for ws in labels:
            ws.append([rid, f"='1 Write'!D{i}&\"\""])
        decide.append([rid, f"='1 Write'!D{i}&\"\"", f"='2 Label A'!C{i}&\"\"", f"='3 Label B'!C{i}&\"\"",
                       f'=IF(C{i}=D{i},"yes","NO")'])
    for ws, col in [(labels[0], "C"), (labels[1], "C"), (decide, "F")]:
        dv = DataValidation(type="list", formula1='"' + ",".join(LABELS) + '"', allow_blank=True)
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}61")
    for ws in wb:
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(wrap_text=True, vertical="top")
    wb.save(SHEET)
    LOCK.write_text(json.dumps({"locked_on": date.today().isoformat(), "app/llm.py sha256": llm_hash()}, indent=2))
    print(f"Wrote {SHEET} and locked app/llm.py")


def load():
    if json.loads(LOCK.read_text())["app/llm.py sha256"] != llm_hash():
        sys.exit("STOP: app/llm.py changed after it was locked. The test would not be independent.")
    wb = load_workbook(SHEET)
    col = lambda title, c: [str(wb[title][f"{c}{i}"].value or "").strip() for i in range(2, 62)]  # noqa: E731
    ids, langs, texts = (col("1 Write", c) for c in "ABD")
    a, b, final = col("2 Label A", "C"), col("3 Label B", "C"), col("4 Decide", "F")
    old = {r["text"].strip().lower() for f in ("data/test_replies_150.json", "app/sample_replies.json")
           for r in json.loads((ROOT / f).read_text(encoding="utf-8"))}
    problems, out = [], []
    for rid, lang, text, la, lb, lf in zip(ids, langs, texts, a, b, final):
        label = la if la == lb else lf
        if not text:
            problems.append(f"{rid}: no reply")
        elif text.lower() in old:
            problems.append(f"{rid}: same text as an old test reply")
        if la not in LABELS or lb not in LABELS:
            problems.append(f"{rid}: label A or B is missing")
        elif label not in LABELS:
            problems.append(f"{rid}: A and B differ, so it needs a final label")
        out.append({"id": rid, "language": LANGS[lang], "expected_intent": label, "text": text})
    if problems:
        sys.exit("\n".join(problems))
    path = ROOT / "data" / "test_replies_new60.json"
    path.write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    agree = {"replies": len(out), "same_label": sum(x == y for x, y in zip(a, b)), "kappa": round(kappa(a, b), 3),
             "per_label": {k: sum(r["expected_intent"] == k for r in out) for k in LABELS}}
    (HERE / "agreement.json").write_text(json.dumps(agree, indent=2))
    print(f"Wrote {path}\n{json.dumps(agree, indent=2)}")


if __name__ == "__main__":
    assert kappa(list("aabb"), list("aabb")) == 1 and kappa(list("aabb"), list("abab")) == 0
    {"make": make, "load": load}[sys.argv[1]]()
