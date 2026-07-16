"""Behavioral-equivalence rig: same request to both runtimes (isolated mode), diff per rules."""
import json
import os
import sys
import urllib.request
from pathlib import Path

PY_URL = os.environ.get("PY_URL", "http://python-agent:8001/invoke")
RS_URL = os.environ.get("RS_URL", "http://rust-agent:8002/invoke")
TOL = float(os.environ.get("FLOAT_TOLERANCE", "1e-9"))
QUERY = os.environ.get("EQUIV_QUERY", "what is this repo about?")
OUT_PATH = Path(os.environ.get("EQUIV_OUT", "report/out/equiv.json"))


def invoke(url):
    req = urllib.request.Request(url, method="POST",
                                 data=json.dumps({"query": QUERY, "request_id": "equiv-fixed"}).encode(),
                                 headers={"content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def compare(py, rs):
    errs = []
    pf, rf = py["ranked_findings"], rs["ranked_findings"]
    if [f["chunk_id"] for f in pf] != [f["chunk_id"] for f in rf]:
        errs.append(f"chunk_id sequence differs: py={[f['chunk_id'] for f in pf]} rs={[f['chunk_id'] for f in rf]}")
    if [f["source"] for f in pf] != [f["source"] for f in rf]:
        errs.append("source sequence differs")
    for i, (a, b) in enumerate(zip(pf, rf)):
        if abs(a["score"] - b["score"]) > TOL:
            errs.append(f"score[{i}] diff {abs(a['score']-b['score']):.2e} > tol {TOL:.0e}")
    for k in ("research_summary", "analysis_summary"):
        if py[k] != rs[k]:
            errs.append(f"{k} differs: py={py[k]!r} rs={rs[k]!r}")
    return errs


def write_result(status, findings=None, errors=None):
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps({
        "status": status,
        "findings": findings,
        "float_tolerance": TOL,
        "errors": errors or [],
    }))


def main():
    try:
        py, rs = invoke(PY_URL), invoke(RS_URL)
        assert py["mode"] == "isolated" and rs["mode"] == "isolated", "both must run isolated mode"
    except Exception as e:
        print(f"EQUIVALENCE ERROR: {e}")
        write_result("error", errors=[str(e)])
        return 1
    errs = compare(py, rs)
    if errs:
        print("EQUIVALENCE FAILED:")
        for e in errs:
            print("  -", e)
        write_result("failed", findings=len(py["ranked_findings"]), errors=errs)
        return 1
    print(f"EQUIVALENCE OK: {len(py['ranked_findings'])} findings match "
          f"(chunk_ids + sources identical, scores within {TOL:.0e}, summaries equal)")
    write_result("ok", findings=len(py["ranked_findings"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
