"""CI check: a fresh rules-only evaluation must reproduce the committed results.

Digital documents must give exactly the same extracted values. Scanned documents go through OCR (ONNX Runtime), whose
numerics can differ slightly between CPUs and operating systems, so a few differing OCR values are tolerated and printed.

    python scripts/compare_eval.py eval/results/dev_lite.json /tmp/fresh/dev_lite.json
"""

import json
import sys

SCANNED_TOLERANCE = 3  # differing field values allowed across all scanned documents


def values(doc):
    return {n: f["got"] for n, f in doc["fields"].items()}, {k: v["exact_rows"] for k, v in doc["tables"].items()}


def main(committed: str, fresh: str) -> None:
    a = {d["doc_id"]: d for d in json.load(open(committed, encoding="utf-8"))["documents"]}
    b = {d["doc_id"]: d for d in json.load(open(fresh, encoding="utf-8"))["documents"]}
    ok, scanned_diffs = a.keys() == b.keys(), 0
    for doc_id, d in a.items():
        (fa, ta), (fb, tb) = values(d), values(b[doc_id])
        diff = {n: (fa[n], fb.get(n)) for n in fa if fa[n] != fb.get(n)}
        tdiff = {k: (ta[k], tb.get(k)) for k in ta if ta[k] != tb.get(k)}
        type_diff = d["predicted_type"] != b[doc_id]["predicted_type"]
        if not (diff or tdiff or type_diff):
            continue
        if d["scanned"]:
            scanned_diffs += len(diff) + len(tdiff) + type_diff
            print(f"~  {doc_id} (scanned) differs: fields {diff} tables {tdiff}")
        else:
            ok = False
            print(f"XX {doc_id} (digital) differs: type {type_diff} fields {diff} tables {tdiff}")
    if scanned_diffs > SCANNED_TOLERANCE:
        ok = False
    print(f"digital documents identical: {ok}; scanned differences: {scanned_diffs} (tolerance {SCANNED_TOLERANCE})")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
