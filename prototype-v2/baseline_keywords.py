"""Score the keyword matcher on a labelled reply set, as a baseline for evaluate.py. Offline.

Run:  .venv\\Scripts\\python baseline_keywords.py [replies.json]   (default: data/test_replies_150.json)
Writes data/eval_results_keyword_<name>.json
"""
import json
import sys
from pathlib import Path

from evaluate import ROOT, metrics, routing_report
from app import llm

src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "test_replies_150.json"
replies = json.loads(src.read_text(encoding="utf-8"))
rows = []
for r in replies:
    out = llm._keywords(r["text"])
    rows.append({"text": r["text"], "language": r["language"], "expected": r["expected_intent"],
                 "predicted": out["intent"], "confidence": out["confidence"]})
res = metrics([r["expected"] for r in rows], [r["predicted"] for r in rows], llm.LABELS)
res["routing"] = routing_report(rows)
res["no_match"] = sum(r["confidence"] == 0.3 for r in rows)
res["accuracy_by_language"] = {
    lang: round(sum(r["expected"] == r["predicted"] for r in rows if r["language"] == lang)
                / sum(r["language"] == lang for r in rows), 3) for lang in sorted({r["language"] for r in rows})}
(ROOT / "data" / f"eval_results_keyword_{src.stem}.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
print(json.dumps({k: v for k, v in res.items() if k not in ("per_intent", "confusion")}, indent=1))
