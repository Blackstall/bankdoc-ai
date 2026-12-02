"""Extraction accuracy against the generator's ground truth.

    python eval/run_eval.py --set dev  --engine lite
    python eval/run_eval.py --set test --engine docling

Metrics
* classification accuracy
* field accuracy: a field is correct when the extracted value equals the printed value (dates as ISO dates, amounts
  within 0.01, text case- and whitespace-insensitive). Missing fields count as wrong.
* table rows: rows aligned to the truth in order; row recall = truth rows reproduced exactly; cell accuracy over all
  truth cells.
* validation: of documents with a deliberate inconsistency, how many had the expected check fail (detection), and of
  clean documents, how many had any arithmetic check fail (false alarms).
* fields a reviewer would be asked to check (status review/missing), and how many of the wrong fields were flagged.
"""

from __future__ import annotations

import argparse
import json
import platform
import re
import statistics
import sys
import time
from collections import defaultdict
from datetime import UTC, datetime
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bankdoc import config  # noqa: E402
from bankdoc.pipeline import clean_tables, process  # noqa: E402
from bankdoc.schemas import FIELD_SPECS  # noqa: E402

ARITH = ("STMT_", "INV_", "FS_", "REG_NUMBER", "REG_APPOINT", "TXR_")


def same(kind: str, a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if kind in ("amount", "percent"):
        try:
            return abs(float(a) - float(b)) <= 0.011
        except (TypeError, ValueError):
            return False
    if kind == "int":
        return str(a) == str(b)
    return re.sub(r"\s+", " ", str(a)).strip().lower() == re.sub(r"\s+", " ", str(b)).strip().lower()


def cell_kind(col: str) -> str:
    return {"debit": "amount", "credit": "amount", "balance": "amount", "unit_price": "amount", "amount": "amount", "quantity": "int"}.get(col, "text")


def score_table(truth: list[dict], got: list[dict]) -> dict:
    cols = list(truth[0].keys()) if truth else []
    sig = lambda r: tuple(str(r.get(c)).lower() for c in cols[:2])  # noqa: E731
    sm = SequenceMatcher(a=[sig(r) for r in truth], b=[sig(r) for r in got], autojunk=False)
    pairs = [(m.a + k, m.b + k) for m in sm.get_matching_blocks() for k in range(m.size)]
    matched = dict(pairs)
    exact = cells_ok = 0
    for i, t in enumerate(truth):
        g = got[matched[i]] if i in matched else None
        ok = [g is not None and same(cell_kind(c), t[c], g.get(c)) for c in cols]
        cells_ok += sum(ok)
        exact += all(ok)
    return {"truth_rows": len(truth), "extracted_rows": len(got), "exact_rows": exact, "cells": len(truth) * len(cols), "cells_ok": cells_ok}


def run(set_name: str, engine: str, limit: int | None = None, llm: bool = False, builtin: bool = True) -> dict:
    folder = config.DEV_DIR if set_name == "dev" else config.TEST_DIR
    truth = json.loads((folder / "truth.json").read_text(encoding="utf-8"))[:limit]
    docs = []
    for t in truth:
        t0 = time.perf_counter()
        res = process((folder / t["file"]).read_bytes(), t["file"], engine=engine, llm=llm, builtin=builtin)
        secs = time.perf_counter() - t0
        dtype = t["doc_type"]
        f_results = {}
        for name, (kind, _req, _l) in FIELD_SPECS[dtype].items():
            got = res.fields.get(name)
            gv = got.value if got else None
            ok = same(kind, t["fields"].get(name), gv)
            f_results[name] = {"ok": ok, "expected": t["fields"].get(name), "got": gv,
                               "flagged": bool(got and got.status in ("review", "missing")), "source": got.source if got else ""}
        tables = clean_tables(res.tables)
        t_results = {k: score_table(rows, tables.get(k, [])) for k, rows in t["tables"].items()}
        failed = sorted({c.id for c in res.validation if c.status == "fail"})
        arith_failed = [c for c in failed if c.startswith(ARITH)]
        docs.append({
            "doc_id": t["doc_id"], "file": t["file"], "doc_type": dtype, "layout": t["layout"], "scanned": t["scanned"],
            "predicted_type": res.classification.doc_type, "type_ok": res.classification.doc_type == dtype,
            "fields": f_results, "tables": t_results, "injected": t["injected"], "expected_failures": t["expected_failures"],
            "failed_checks": failed, "arith_failed": arith_failed,
            "detected": bool(t["expected_failures"]) and set(t["expected_failures"]) <= set(failed),
            "false_alarm": not t["expected_failures"] and bool(arith_failed),
            "seconds": round(secs, 3), "pages": res.pages, "ocr_pages": res.ocr_pages,
            "assist": res.assist,
        })
        bad = [n for n, f in f_results.items() if not f["ok"]]
        print(f"{t['doc_id']} {dtype:21s} {t['layout']}{' scan' if t['scanned'] else '     '} type={'ok' if docs[-1]['type_ok'] else res.classification.doc_type} "
              f"fields {len(f_results) - len(bad)}/{len(f_results)} {('wrong: ' + ', '.join(bad)) if bad else ''} "
              f"checks_failed={failed} {secs:.1f}s", flush=True)
    return {"set": set_name, "engine": engine, "llm_assist": llm, "builtin_vocabulary": builtin, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "platform": f"{platform.system()} {platform.machine()}", "aggregate": aggregate(docs), "documents": docs}


def _pct(a, b):
    return round(100 * a / b, 1) if b else None


def aggregate(docs: list[dict]) -> dict:
    def fields_of(ds):
        fs = [f for d in ds for f in d["fields"].values()]
        return {"fields": len(fs), "correct": sum(f["ok"] for f in fs), "accuracy_pct": _pct(sum(f["ok"] for f in fs), len(fs))}

    def tables_of(ds):
        ts = [t for d in ds for t in d["tables"].values()]
        tr, ex, c, ok = (sum(t[k] for t in ts) for k in ("truth_rows", "exact_rows", "cells", "cells_ok"))
        return {"rows": tr, "exact_rows": ex, "row_recall_pct": _pct(ex, tr), "cell_accuracy_pct": _pct(ok, c)}

    groups = defaultdict(list)
    for d in docs:
        groups[f"type:{d['doc_type']}"].append(d)
        groups[f"layout:{d['layout']}"].append(d)
        groups["scanned" if d["scanned"] else "digital"].append(d)
    wrong = [f for d in docs for f in d["fields"].values() if not f["ok"]]
    inj = [d for d in docs if d["expected_failures"]]
    clean = [d for d in docs if not d["expected_failures"]]
    secs = [d["seconds"] for d in docs]
    per_field = defaultdict(lambda: [0, 0])
    for d in docs:
        for n, f in d["fields"].items():
            per_field[f"{d['doc_type']}.{n}"][0] += f["ok"]
            per_field[f"{d['doc_type']}.{n}"][1] += 1
    return {
        "documents": len(docs),
        "classification_accuracy_pct": _pct(sum(d["type_ok"] for d in docs), len(docs)),
        "fields": fields_of(docs),
        "tables": tables_of(docs),
        "by_group": {k: {"documents": len(v), "fields": fields_of(v), "tables": tables_of(v)} for k, v in sorted(groups.items())},
        "validation": {"documents_with_injected_error": len(inj), "detected": sum(d["detected"] for d in inj),
                       "detection_pct": _pct(sum(d["detected"] for d in inj), len(inj)),
                       "clean_documents": len(clean), "false_alarms": sum(d["false_alarm"] for d in clean),
                       "false_alarm_pct": _pct(sum(d["false_alarm"] for d in clean), len(clean))},
        "review": {"fields_flagged": sum(f["flagged"] for d in docs for f in d["fields"].values()),
                   "wrong_fields": len(wrong), "wrong_fields_flagged": sum(f["flagged"] for f in wrong),
                   "wrong_flagged_pct": _pct(sum(f["flagged"] for f in wrong), len(wrong))},
        "per_field_accuracy": {k: f"{a}/{b}" for k, (a, b) in sorted(per_field.items()) if a < b},
        "llm_assist": {"documents_assisted": sum(bool(d["assist"].get("used")) for d in docs),
                       "labels_mapped": sum(len(d["assist"].get("mapped") or {}) for d in docs),
                       "errors": sum(bool(d["assist"].get("error")) for d in docs),
                       "latency_ms_p50": round(statistics.median([d["assist"]["latency_ms"] for d in docs if d["assist"].get("latency_ms")] or [0]), 1)},
        "seconds_per_document": {"p50": round(statistics.median(secs), 2), "max": round(max(secs), 2),
                                 "digital_p50": round(statistics.median([d["seconds"] for d in docs if not d["scanned"]] or [0]), 2),
                                 "scanned_p50": round(statistics.median([d["seconds"] for d in docs if d["scanned"]] or [0]), 2)},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["dev", "test"], default="dev")
    ap.add_argument("--engine", choices=["lite", "docling"], default="lite")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--llm", action="store_true", help="enable the LLM label-mapping fallback")
    ap.add_argument("--llm-only", action="store_true", help="drop the built-in vocabulary: measures the LLM mapping on its own")
    ap.add_argument("--out-dir", default=str(ROOT / "eval" / "results"))
    a = ap.parse_args()
    res = run(a.set, a.engine, a.limit, llm=a.llm or a.llm_only, builtin=not a.llm_only)
    suffix = "_llmonly" if a.llm_only else ("_llm" if a.llm else "")
    out = Path(a.out_dir) / f"{a.set}_{a.engine}{suffix}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")
    agg = res["aggregate"]
    print(json.dumps({k: agg[k] for k in ("classification_accuracy_pct", "fields", "tables", "validation", "review", "llm_assist", "seconds_per_document")}, indent=1))
    print("wrong fields by name:", agg["per_field_accuracy"])
    print("wrote", out)


if __name__ == "__main__":
    main()
