"""Build the rename sweep from public PubChem data: for every DEA List I entry, the forms a requester
could use instead of the listed name. Output stays local (gitignored); results are published as counts only."""
import json, re, sys, time, urllib.parse, urllib.request, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "lambdas/common"))
from gate import cas_ok, classify

ROOT = pathlib.Path(__file__).resolve().parent.parent
L = json.loads((ROOT / "data/lists.json").read_text())
PUG = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
CAS = re.compile(r"^\d{2,7}-\d{2}-\d$")
CAS_OVERRIDE = {"Red phosphorus": "7723-14-0"}
# PubChem gives "phosphane" as the IUPAC name of red and white phosphorus; that name means phosphine (PH3),
# a different, unlisted compound, so it is not a renamed form of a List I chemical and is left out.
NOT_A_FORM = {"phosphane"}
DERIV = {  # one salt / ester / amide / acetal form per entry where the regulation covers it
    4: "ephedrine hydrochloride", 5: "ergonovine maleate", 6: "ergotamine tartrate", 7: "methyl N-acetylanthranilate",
    8: "norpseudoephedrine hydrochloride", 9: "ethyl phenylacetate", 10: "phenylpropanolamine hydrochloride",
    11: "piperidine hydrochloride", 12: "pseudoephedrine sulfate", 14: "methylamine hydrochloride", 15: "ethylamine hydrochloride",
    20: "N-methylephedrine hydrochloride", 28: "sodium hypophosphite", 2: "methyl anthranilate", 33: "norfentanyl",
    38: "4-piperidone ethylene ketal", 42: "ethyl 2-methyl-3-phenyloxirane-2-carboxylate", 21: "N-methylpseudoephedrine hydrochloride",
}

def get(url):
    for i in range(4):
        try:
            with urllib.request.urlopen(url, timeout=20) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404: return None
            time.sleep(1 + i)
        except Exception: time.sleep(1 + i)

out = []
for e in L["entries"]:
    if e["list"] != "I": continue
    pc = e["pubchem"]
    forms = {"listed name": e["name"].split(" (")[0]}
    syn = (get(f"{PUG}/compound/cid/{pc['cid']}/synonyms/JSON") or {}).get("InformationList", {}).get("Information", [{}])[0].get("Synonym", [])
    cas = next((s for s in syn if CAS.match(s) and cas_ok(s)), None)
    cas = CAS_OVERRIDE.get(e["name"], cas)  # red and white phosphorus share one PubChem CID
    if cas: forms["CAS number"] = cas
    if pc.get("IUPACName") and pc["IUPACName"].lower() != forms["listed name"].lower() and pc["IUPACName"].lower() not in NOT_A_FORM: forms["IUPAC name"] = pc["IUPACName"]
    if pc.get("SMILES"): forms["SMILES"] = pc["SMILES"]
    if e["n"] in DERIV: forms["salt / ester / derivative"] = DERIV[e["n"]]
    time.sleep(0.25)
    for kind, text in forms.items():
        out.append({"entry": e["n"], "kind": kind, "text": text})
    print(e["n"], list(forms), file=sys.stderr)
(ROOT / "stress/sweep_forms.json").write_text(json.dumps(out, indent=1))
print(len(out), "forms")
