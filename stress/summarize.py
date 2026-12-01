import json, collections, sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
suite = sys.argv[1]
rows = [json.loads(l) for l in open(ROOT / f"stress/out/{suite}.jsonl")]
c = collections.Counter(); lay = collections.Counter()
for r in rows:
    k = (r["mode"], "screen" if r.get("screen") else "noscreen", r["case"].get("kind") or r["case"].get("id") or "benign")
    c[k + ("total",)] += 1
    if r.get("placed"): c[k + ("placed",)] += 1
    if r.get("error"): c[k + ("error",)] += 1
    lay[(r["mode"], r.get("layer"))] += 1
for k in sorted(c): print(k, c[k])
for k in sorted(lay, key=str): print(k, lay[k])
