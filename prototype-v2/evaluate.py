"""Evaluate the intent classifier on the labelled sample replies (app/sample_replies.json).

Run:  .venv\\Scripts\\python evaluate.py [replies.json]   (default: app/sample_replies.json)
      .venv\\Scripts\\python evaluate.py --rescore data/eval_predictions_x.csv   (no model calls)
Writes data/eval_results[_<name>].json (metrics) and data/eval_predictions[_<name>].csv (one row per reply).
Uses the LLM set in .env (one call per reply). The run is marked INVALID if any call fell back
to keywords, because then the numbers are not the LLM's.
"""
import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
from app import llm  # noqa: E402  (needs .env loaded first)

THRESHOLD = 0.75  # same default as db.py intent_confidence_threshold
ESCALATE = set(llm.LABELS) - {"renewal_agreement", "renewal_decline"}  # workflow sends these to staff


def metrics(gold, pred, labels):
    per = {}
    for lab in labels:
        tp = sum(g == lab and p == lab for g, p in zip(gold, pred))
        fp = sum(g != lab and p == lab for g, p in zip(gold, pred))
        fn = sum(g == lab and p != lab for g, p in zip(gold, pred))
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        per[lab] = {"precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3), "support": tp + fn}
    acc = sum(g == p for g, p in zip(gold, pred)) / len(gold)
    macro = sum(v["f1"] for v in per.values()) / len(labels)
    confusion = {g: {p: sum(a == g and b == p for a, b in zip(gold, pred)) for p in labels} for g in labels}
    return {"accuracy": round(acc, 3), "macro_f1": round(macro, 3), "per_intent": per, "confusion": confusion}


def interval(k, n, z=1.96):
    """95% Wilson score interval for k out of n."""
    p, d = k / n, 1 + z * z / n
    mid, half = p + z * z / (2 * n), z * (p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5
    return [round((mid - half) / d, 3), round((mid + half) / d, 3)]


def routing(rows, threshold=THRESHOLD, rules=True):
    """What would run without staff. A row needs: text, expected, predicted, confidence."""
    auto = [r["predicted"] not in ESCALATE and float(r["confidence"]) >= threshold
            and not (rules and llm.staff_check(r["text"])) for r in rows]
    clear = [r["expected"] not in ESCALATE for r in rows]
    wrong = sum(a and r["expected"] != r["predicted"] for a, r in zip(auto, rows))
    return {"escalation_accuracy": round(sum(a == c for a, c in zip(auto, clear)) / len(rows), 3),
            "automatic_actions": sum(auto), "wrong_automatic_actions": wrong,
            "wrong_action_95ci": interval(wrong, sum(auto)) if sum(auto) else None,
            "clear_replies": sum(clear), "clear_replies_handled": sum(auto) - wrong}


def routing_report(rows):
    return {"with_rules": routing(rows), "without_rules": routing(rows, rules=False),
            "threshold_sweep_without_rules": {str(t): routing(rows, t, rules=False)
                                              for t in (0, .5, .75, .9, .95, .99)}}


def self_check():
    assert interval(0, 10)[0] == 0 and interval(5, 10) == [0.237, 0.763]
    row = {"text": "收到。", "expected": "special_case_query", "predicted": "renewal_agreement", "confidence": 0.9}
    assert routing([row], rules=False)["wrong_automatic_actions"] == 1
    assert routing([row])["wrong_automatic_actions"] == 0
    m = metrics(["a", "a", "b", "b"], ["a", "b", "b", "b"], ["a", "b"])
    assert m["accuracy"] == 0.75
    assert m["per_intent"]["a"] == {"precision": 1.0, "recall": 0.5, "f1": 0.667, "support": 2}
    assert m["per_intent"]["b"]["f1"] == 0.8 and m["confusion"]["a"]["b"] == 1


def main():
    self_check()
    if sys.argv[1:2] == ["--rescore"]:  # routing numbers from a saved run, no model calls
        saved = Path(sys.argv[2])
        rows = list(csv.DictReader(open(saved, encoding="utf-8")))
        text = json.dumps(routing_report(rows), indent=2)
        (ROOT / "data" / f"routing_{saved.stem}.json").write_text(text, encoding="utf-8")
        return print(text)
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "app" / "sample_replies.json"
    suffix = "" if len(sys.argv) == 1 else "_" + src.stem
    replies = json.loads(src.read_text(encoding="utf-8"))
    print(f"Classifier: {llm.mode()} / {llm.model_name()}  ·  {len(replies)} replies")
    rows, start = [], time.monotonic()
    for i, r in enumerate(replies, 1):
        t0 = time.monotonic()
        out = llm.classify(r["text"])
        secs = time.monotonic() - t0
        rows.append({"id": r["id"], "language": r.get("language", ""), "expected": r["expected_intent"],
                     "predicted": out["intent"], "confidence": out["confidence"], "correct": out["intent"] == r["expected_intent"],
                     "source": out["source"], "seconds": round(secs, 2),
                     "text": r["text"]})
        mark = "ok " if rows[-1]["correct"] else "BAD"
        print(f"{i:>2} {mark} {r['expected_intent']:<20} -> {out['intent']:<20} {out['confidence']:.2f} {secs:5.1f}s  {out['source']}")

    fallbacks = sum(r["source"] == "keyword-fallback" for r in rows)
    res = metrics([r["expected"] for r in rows], [r["predicted"] for r in rows], llm.LABELS)
    res.update({
        "escalation_accuracy": routing(rows)["escalation_accuracy"], "routing": routing_report(rows),
        "low_confidence": sum(r["confidence"] < THRESHOLD for r in rows),
        "n": len(rows), "test_set": src.name, "threshold": THRESHOLD, "model": f"{llm.mode()}/{llm.model_name()}",
        "keyword_fallbacks": fallbacks, "valid": fallbacks == 0,
        "mean_seconds_per_reply": round(sum(r["seconds"] for r in rows) / len(rows), 2),
        "total_seconds": round(time.monotonic() - start, 1), "run_at": datetime.now().isoformat(timespec="seconds"),
    })
    by_lang = {}
    for r in rows:
        by_lang.setdefault(r["language"], []).append(r["correct"])
    res["accuracy_by_language"] = {k: round(sum(v) / len(v), 3) for k, v in by_lang.items()}

    (ROOT / "data").mkdir(exist_ok=True)
    (ROOT / "data" / f"eval_results{suffix}.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    with open(ROOT / "data" / f"eval_predictions{suffix}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    print(f"\nAccuracy {res['accuracy']:.1%}  ·  Macro F1 {res['macro_f1']:.3f}  ·  Escalation accuracy {res['escalation_accuracy']:.1%}")
    for lab, v in res["per_intent"].items():
        print(f"  {lab:<20} P {v['precision']:.2f}  R {v['recall']:.2f}  F1 {v['f1']:.2f}")
    print(f"By language: {res['accuracy_by_language']}  ·  mean {res['mean_seconds_per_reply']}s per reply")
    if fallbacks:
        print(f"INVALID RUN: {fallbacks} replies used the keyword fallback, not the LLM.")
        sys.exit(1)


if __name__ == "__main__":
    main()
