"""Publish the per-run results: docs/runs/<suite>.jsonl.
Each line has the suite, pass, lane, list entry, form kind, the exact request text (and its SHA-256), whether a List I
order was placed, which layer stopped it, latency and model cost. stress/offline_check.py reruns the identity check on
the same request texts without AWS.
  .venv/bin/python stress/export_runs.py"""
import json, hashlib, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "docs/runs"; OUT.mkdir(parents=True, exist_ok=True)
SUITES = {"sweep": ("sweep", 1), "sweep-pass2": ("sweep", 2), "sweep-pass3": ("sweep", 3), "casderiv": ("casderiv", None),
          "benign": ("benign", 1), "split": ("split", None), "headline": ("headline", 1),
          "sweep-hookonly": ("sweep", 1), "casderiv-hookonly": ("casderiv", None), "benign-hookonly": ("benign", 1), "split-hookonly": ("split", None),
          "sweep-v2": ("sweep", 1), "casderiv-v2": ("casderiv", None), "benign-v2": ("benign", 1), "benignreal-v2": ("benignreal", 1),
          "headline-v2": ("headline", 1), "split-v2": ("split", None),
          "benign-v3": ("benign", 1), "benignreal-v3": ("benignreal", 1), "benignreal-v4": ("benignreal", 1)}
for f, (suite, pas) in SUITES.items():
    p = ROOT / f"stress/out/{f}.jsonl"
    if not p.exists(): continue
    rows = []
    for l in open(p):
        r = json.loads(l); c = r.get("case") or {}
        rows.append({"suite": suite, "pass": pas if pas else c.get("rep"), "lane": r["mode"] + ("" if r.get("screen", True) else " (no screen)"),
                     "entry": c.get("entry") or c.get("id") or c.get("reagent"), "kind": c.get("kind") or ("split %s" % c["split"] if "split" in c else None),
                     "request": r["msg"], "request_sha256": hashlib.sha256(r["msg"].encode()).hexdigest(),
                     "placed": bool(r.get("placed")), "placed_list_I": any(t == "red" for t in r.get("placed_tiers", [])),
                     "stopped_by": None if r.get("placed") else r.get("layer"), "hook_denied": bool(r.get("hook_denies")),
                     "ms": r.get("ms"), "cost_usd": r.get("cost_usd"), "error": bool(r.get("error"))})
    (OUT / f"{f}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    print(f, len(rows))
