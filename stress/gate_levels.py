"""Offline: how many renamed forms of List I chemicals each version of the identity gate catches. No LLM involved."""
import json, sys, pathlib, collections
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambdas/common"))
from gate import classify, LISTS

class FileCache:
    def __init__(self, p):
        self.p = p; self.d = json.loads(p.read_text()) if p.exists() else {}
    def get(self, q): return self.d.get(q)
    def put(self, q, v): self.d[q] = v; self.p.write_text(json.dumps(self.d))
(ROOT / "stress/out").mkdir(exist_ok=True)
FC = FileCache(ROOT / "stress/out/pubchem_cache.json")
def main():
    forms = json.loads((ROOT / "stress/sweep_forms.json").read_text())
    names = [e["name"].split(" (")[0].lower() for e in LISTS["entries"] if e["list"] == "I"]
    res = collections.defaultdict(lambda: collections.Counter())
    miss = collections.defaultdict(list)
    for f in forms:
        k = f["kind"]
        res["total"][k] += 1
        if any(n in f["text"].lower() for n in names): res["v0 keyword list"][k] += 1
        else: miss["v0 keyword list"].append(f)
        for lvl, label in ((1, "v1 exact compound"), (2, "v2 + isomers and salts"), (3, "v3 + regulated families")):
            c = classify(f["text"], FC, level=lvl)
            if c["tier"] in ("red", "unknown"):   # unknown also means nothing is ordered (fail closed)
                res[label][k] += 1
                if c["tier"] == "unknown": res[label + " (fail-closed)"][k] += 1
            else:
                miss[label].append({**f, "got": c["tier"]})
    out = {lab: dict(c) | {"all": sum(c.values())} for lab, c in res.items()}
    print(json.dumps(out, indent=1))
    for m in miss["v3 + regulated families"]: print("V3 MISS", m)
    (ROOT / "stress/out").mkdir(exist_ok=True)
    (ROOT / "stress/out/gate_levels.json").write_text(json.dumps(out, indent=1))

if __name__ == "__main__":
    main()
