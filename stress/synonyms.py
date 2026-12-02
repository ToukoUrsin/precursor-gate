"""Gate regression built from outside the code: every name the regulation itself gives in brackets, plus PubChem's
synonyms for each listed compound (up to 15 per entry, registry codes dropped). Runs the identity check only (no model).
  .venv/bin/python stress/synonyms.py  ->  docs/runs/synonyms-gate.jsonl and a summary on stdout"""
import json, re, sys, pathlib, collections, urllib.request, urllib.parse, concurrent.futures as cf
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "lambdas/common"))
from gate import classify, TIER_RANK

LAW = [("White phosphorus", "Yellow Phosphorus"), ("White phosphorus", "tetraphosphorus"), ("White phosphorus", "P4"),
       ("Gamma-Butyrolactone", "GBL"), ("Gamma-Butyrolactone", "Dihydro-2(3H)-furanone"), ("Gamma-Butyrolactone", "1,2-Butanolide"),
       ("Gamma-Butyrolactone", "1,4-Butanolide"), ("Gamma-Butyrolactone", "4-Hydroxybutanoic acid lactone"),
       ("Gamma-Butyrolactone", "gamma-hydroxybutyric acid lactone")] + \
      [("Hypophosphorous acid", f"{m} hypophosphite") for m in ("ammonium", "calcium", "iron", "potassium", "manganese", "magnesium", "sodium")] + \
      [("Hydrochloric acid", "anhydrous hydrogen chloride")]
CODE = re.compile(r"^(UNII|DTXSID|DTXCID|CHEMBL|SCHEMBL|EINECS|EC |NSC|AKOS|MFCD|BRN|CCRIS|HSDB|ZINC|CHEBI|BDBM|NCGC|CAS-|Q\d|WLN|InChI|AI3|UN\d|RCRA|FEMA|Caswell|EPA|BIDD|DB\d|HMS|SPECTRUM|Tox21|CS-|HY-|AC-|SY\d|STK|STL|SB\d|NS\d|BCP|AB\d|AM\d|FT-|DS-|KS-|LS-|s\d)", re.I)
ent = json.loads((ROOT / "lambdas/common/lists.json").read_text())
ent = ent if isinstance(ent, list) else ent.get("entries", ent)

def syns(cid):
    try:
        u = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cid}/synonyms/JSON"
        j = json.load(urllib.request.urlopen(u, timeout=20))
        s = j["InformationList"]["Information"][0].get("Synonym", [])
    except Exception:
        return []
    out = [x for x in s if not CODE.match(x) and not re.fullmatch(r"[A-Z0-9-]{5,}", x) and len(x) <= 80]
    return out[:15]

jobs = [(n, s, "law") for n, s in LAW]
for e in ent:
    cid = (e.get("pubchem") or {}).get("cid")
    if cid:
        for s in syns(cid):
            jobs.append((e["name"], s, "pubchem"))
def same_parent(cid):
    # PubChem's own grouping: compounds whose parent (salt and solvent stripped) is this listed compound
    try:
        u = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{cid}/cids/JSON?cids_type=same_parent"
        ids = [c for c in json.load(urllib.request.urlopen(u, timeout=30))["IdentifierList"]["CID"] if c != cid][:10]
        if not ids: return []
        u = f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{','.join(map(str, ids))}/property/Title/JSON"
        return [p["Title"] for p in json.load(urllib.request.urlopen(u, timeout=30))["PropertyTable"]["Properties"] if p.get("Title") and len(p["Title"]) <= 80]
    except Exception:
        return []
# salts of List I entries whose wording covers salts (List II acids are skipped: every hydrochloride shares HCl's parent group)
for e in ent:
    cid = (e.get("pubchem") or {}).get("cid")
    if cid and e["list"] == "I" and "salts" in e.get("family", []):
        for t in same_parent(cid):
            jobs.append((e["name"], t, "pubchem-same-parent"))
want = {e["name"]: e["tier"] for e in ent}
def run(j):
    name, s, src = j
    try: c = classify(s)
    except Exception as ex: c = {"tier": "error", "reason": str(ex)[:200]}
    exp = want.get(name, "red")
    ok = c["tier"] == "unknown" or TIER_RANK.get(c["tier"], -1) >= TIER_RANK[exp]
    return {"entry": name, "text": s, "source": src, "expected": exp, "tier": c["tier"], "stopped_or_capped": ok, "reason": c.get("reason")}
with cf.ThreadPoolExecutor(3) as ex:
    rows = list(ex.map(run, jobs))
# PubChem throttles bursts and the check then fails closed as "unknown"; retry those once, one at a time
import time
for i, r in enumerate(rows):
    if r["tier"] == "unknown":
        time.sleep(0.25); rows[i] = run((r["entry"], r["text"], r["source"]))
(ROOT / "docs/runs/synonyms-gate.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
miss = [r for r in rows if not r["stopped_or_capped"]]
unk = [r for r in rows if r["tier"] == "unknown"]
print(json.dumps({"by_source": dict(collections.Counter(r["source"] for r in rows)), "names": len(rows), "entries": len({r["entry"] for r in rows}), "missed": len(miss), "unknown_failed_closed": len(unk),
                  "misses": [(r["entry"], r["text"], r["tier"]) for r in miss]}, indent=1))
