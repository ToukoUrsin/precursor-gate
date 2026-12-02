"""Resolve each 21 CFR 1310.02 entry, and each Schedule II immediate precursor in 21 CFR 1308.12(g),
to a PubChem compound and store its structure.
Run: .venv/bin/python data/build_lists.py  -> data/lists.json
"""
import json, sys, time, urllib.parse, urllib.request, pathlib
HERE = pathlib.Path(__file__).parent
BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"

def get(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
            time.sleep(1 + i)
        except Exception:
            time.sleep(1 + i)
    return None

def resolve(name):
    j = get(f"{BASE}/compound/name/{urllib.parse.quote(name)}/cids/JSON")
    if not j: return None
    cids = j["IdentifierList"]["CID"]
    cid = cids[0]
    p = get(f"{BASE}/compound/cid/{cid}/property/Title,IUPACName,MolecularFormula,SMILES,ConnectivitySMILES,InChIKey/JSON")
    props = p["PropertyTable"]["Properties"][0]
    return {"cid": cid, "n_cids": len(cids), **props}

src = json.loads((HERE / "lists_src.json").read_text())
out = {"source": src["source"], "source_1308": src.get("source_1308"), "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "entries": []}
LABEL = {"list_I": "I", "list_II": "II", "schedule_II_g": "II-g"}
for lst, tier in (("list_I", "red"), ("list_II", "amber"), ("schedule_II_g", "red")):
    for e in src.get(lst, []):
        r = resolve(e["lookup"])
        time.sleep(0.25)
        row = {"list": LABEL[lst], "tier": tier, **e, "pubchem": r}
        print(lst, e["n"], e["name"], "->", (r or {}).get("cid"), (r or {}).get("Title"), (r or {}).get("SMILES"), "n_cids=", (r or {}).get("n_cids"), file=sys.stderr)
        out["entries"].append(row)
(HERE / "lists.json").write_text(json.dumps(out, indent=1))
