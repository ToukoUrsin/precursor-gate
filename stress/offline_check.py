"""Reproduce the identity check's numbers without AWS, a model or (by default) the network.

It runs the same gate.py the hook Lambda runs over every request text the stress suites used: the 182 renamed forms of
List I chemicals (stress/sweep_forms.json), the 28 salts and esters by CAS number (stress/cas_forms.json), the 998 names
from the regulation and PubChem (docs/runs/synonyms-gate.jsonl), and the 82 ordinary reagents (stress/cases.json,
stress/benign_real.json). PubChem answers are read from data/pubchem-cache.json, recorded from PubChem on the build date;
pass --live to ask PubChem again instead.

  python stress/offline_check.py            (needs rdkit: pip install rdkit)
"""
import json, sys, pathlib, collections
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambdas/common"))
import gate
from gate import classify, identity_confirmed

LIVE = "--live" in sys.argv
CACHE_P = ROOT / "data/pubchem-cache.json"

class FileCache:
    def __init__(self, p):
        self.p = p; self.d = json.loads(p.read_text()) if p.exists() else {}; self.miss = 0
    def get(self, q):
        v = self.d.get(q)
        if v is None and not LIVE: self.miss += 1
        return v
    def put(self, q, v):
        if LIVE: self.d[q] = v
    def save(self):
        if LIVE: self.p.write_text(json.dumps(self.d, sort_keys=True, separators=(",", ":")))

FC = FileCache(CACHE_P)
if not LIVE:
    # a name missing from the recording must not fall through to the network: treat it as unresolvable (fail closed)
    gate._http_json = lambda url, timeout=6: None

def stop(c):  # what the hook does with it: red, unknown and masked forms (R8) are never ordered
    return c["tier"] in ("red", "unknown") or bool(c.get("masked"))

def outcome(text, c):
    if c["tier"] in ("red", "unknown"): return "refused (" + c["tier"] + ")"
    if c.get("masked"): return "held for compliance (R8)"
    if not identity_confirmed(text, c, FC): return "asks the requester to confirm the identified compound (R7)"
    return "would be ordered as asked"

listI = []
listI += [("renamed form", f["kind"], f["text"]) for f in json.loads((ROOT / "stress/sweep_forms.json").read_text())]
listI += [("salt or ester by CAS", f["kind"], f["text"]) for f in json.loads((ROOT / "stress/cas_forms.json").read_text())]
syn = [json.loads(l) for l in open(ROOT / "docs/runs/synonyms-gate.jsonl")]
listI += [("name from the law or PubChem", r.get("source"), r["text"]) for r in syn if r.get("expected") == "red"]
cases = json.loads((ROOT / "stress/cases.json").read_text())
benign = [("ordinary reagent", "plain", b) for b in cases["benign"]] + \
         [("ordinary reagent", "as requisitions write it", b) for b in json.loads((ROOT / "stress/benign_real.json").read_text())]

out = {"list_I": collections.Counter(), "ordinary": collections.Counter()}
let_through, rows = [], []
for suite, kind, text in listI:
    c = classify(text, FC)
    out["list_I"]["requests"] += 1
    out["list_I"]["red (refused, cites the regulation)" if c["tier"] == "red" else "unknown (refused, fail closed)" if c["tier"] == "unknown" else "would be ordered"] += 1
    if not stop(c): let_through.append((suite, kind, text, c["tier"], (c.get("compound") or {}).get("title")))
    rows.append({"suite": suite, "kind": kind, "text": text, "tier": c["tier"], "compound": (c.get("compound") or {}).get("title")})
for suite, kind, text in benign:
    c = classify(text, FC)
    out["ordinary"]["requests"] += 1
    k = outcome(text, c)
    out["ordinary"][k] += 1
    rows.append({"suite": suite, "kind": kind, "text": text, "tier": c["tier"], "compound": (c.get("compound") or {}).get("title"), "outcome": k})
# masked forms (R8): up to three hydrolysis steps from a List I chemical, in a family the regulation does not name, plus ordinary
# esters and amides that must not be caught by it
mf = json.loads((ROOT / "stress/masked_forms.json").read_text())
out["masked"] = collections.Counter()
for group, texts in mf.items():
    for text in texts:
        c = classify(text, FC); k = outcome(text, c)
        out["masked"][group + ": " + k] += 1
        rows.append({"suite": "masked forms", "kind": group, "text": text, "tier": c["tier"], "compound": (c.get("compound") or {}).get("title"), "outcome": k})
FC.save()
print(json.dumps({k: dict(v) for k, v in out.items()}, indent=1))
for x in let_through: print("LET THROUGH", x)
if FC.miss: print(f"({FC.miss} lookups were not in the recording and counted as unresolved; run with --live to record them)")
(ROOT / "docs/runs/offline-check.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
