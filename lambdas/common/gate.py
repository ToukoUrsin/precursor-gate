"""Precursor Gate: decide what a requested chemical IS, then check it against 21 CFR 1310.02.

The model never decides identity. This module takes the text the agent passed to a tool
(name, CAS number, SMILES or InChI), resolves it to a structure (PubChem or RDKit), and
checks the structure against each listed entry the way the regulation words it:
"its salts", "optical isomers", "its esters", "its amides, its carbamates", "its acetals".

Tiers:  red    = DEA List I, the Schedule II immediate precursors and the controlled substances of Schedules I-V
                 -> never ordered by the agent; referral to the compliance officer
        amber  = DEA List II -> allowed within quantity caps; above caps needs manager approval
        green  = identified, not listed
        unknown= could not identify exactly one structure -> no order (fail closed)
"""
import json, os, random, re, time, unicodedata, urllib.parse, urllib.request, urllib.error
from rdkit import Chem, RDLogger
from rdkit.Chem.MolStandardize import rdMolStandardize

RDLogger.DisableLog("rdApp.*")
HERE = os.path.dirname(os.path.abspath(__file__))
PUG = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
TIER_RANK = {"green": 0, "unknown": 1, "amber": 2, "red": 3}

with open(os.path.join(HERE, "lists.json")) as f:
    LISTS = json.load(f)
# controlled substances, Schedules I-V (21 CFR 1308.11-1308.15), resolved by data/build_schedules.py
SCHEDULES = {"entries": []}
if os.path.exists(os.path.join(HERE, "schedules.json")):
    with open(os.path.join(HERE, "schedules.json")) as f:
        SCHEDULES = json.load(f)

def _key(mol):
    try:
        return Chem.MolToInchiKey(mol) or None
    except Exception:
        return None

def _block1(k):
    return k.split("-")[0] if k else None

ENTRIES = []
for e in LISTS["entries"] + SCHEDULES["entries"]:
    pc = e["pubchem"]
    m = Chem.MolFromSmiles(pc["SMILES"])
    if m is None: continue
    k = _key(m)
    fam = list(e["family"])
    # 1308.13(f) anabolic steroids (code 4000) and rows that say "esters" cover the drug's esters too
    if e["list"].startswith("CS-") and (e["code"] == "4000" or "ester" in (e.get("text") or "").lower()) and "esters" not in fam:
        fam.append("esters")
    ENTRIES.append({**{x: e[x] for x in ("list", "tier", "n", "name", "code")}, "family": fam, "cite": e.get("cite"),
                    "cid": pc["cid"], "key": k, "b1": _block1(k), "smiles": pc["SMILES"],
                    # the schedules' "salts" means salts of that drug, not every compound with the same heavy-atom graph
                    "noskel": e["list"].startswith("CS-")})

# stereoisomers the schedules leave uncontrolled (dextromethorphan): never matched to a schedule entry
CS_EXCLUDE = {x.get("InChIKey") for x in SCHEDULES.get("exclude", []) if x.get("InChIKey")}

# ---------- resolution ----------
CAS_RE = re.compile(r"^(\d{2,7})-(\d{2})-(\d)$")

def cas_ok(s):
    m = CAS_RE.match(s)
    if not m: return False
    digits = (m.group(1) + m.group(2))[::-1]
    return sum((i + 1) * int(d) for i, d in enumerate(digits)) % 10 == int(m.group(3))

def _http_json(url, timeout=6):
    """PubChem asks for at most 5 requests a second and answers 503 when busy: retry with backoff before failing closed."""
    req = urllib.request.Request(url, headers={"User-Agent": "precursor-gate/1.0"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return None
            if e.code not in (429, 500, 502, 503, 504) or attempt == 3:
                raise
        except (urllib.error.URLError, TimeoutError):
            if attempt == 3:
                raise
        time.sleep(0.4 * 2 ** attempt + random.random() * 0.3)

def looks_like_smiles(s):
    if " " in s or len(s) < 2: return False
    if s.startswith("InChI="): return False
    if not re.search(r"[=#()\[\]@+\\/]|\d", s): return False
    return Chem.MolFromSmiles(s) is not None

# Grade, form and purity words as suppliers and requisitions write them. Only these exact words are removed; any other word
# stays in the name, so "sodium chloride, actually ephedrine" still fails to resolve and is refused.
DESCRIPTORS = (r"(?<!\w)(?:[A-Za-z/]+-grade|\d+(?:\.\d+)?\s*(?:kg|g|L|mL|lb|gal)\s+(?:pail|drum|bottle|jug|can|bag|carboy|container|pack|keg|tote)|(?:in (?:a |an )?)?(?:pail|drum|carboy|jerrican|bulk pack)|(?:NMR|FT-IR|IR|HPLC|GC|ACS|LC/MS|LC-MS|reagent|technical|USP|FCC|EP|BP) grade|Optima(?:™|®)?|indicating|solid|viscous liquid|beads|\((?:titration|T|GC|HPLC|NMR)\)|\(\s*(?:w/w|w/v|v/v)\s*\)|"
               r"contains (?:[≤<~]?\s*\d+(?:[-–]\d+)? ?ppm )?(?:BHT|MEHQ|TBC|amylene|ethanol|(?:monomethyl ether )?hydroquinone|4-tert-butylcatechol|copper|silver|2-methyl-2-butene|phenothiazine|(?:potassium|calcium) carbonate)(?: \(\w+\))? as (?:inhibitor|stabilizer)|contains [\d.]+ ?% ?\(v/v\) TMS|(?:HPLC|ACS|LC-MS|GC) ?Plus|grade (?:I{1,3}|[1-3])|for Grignard reactions?|Adams'? catalyst|"
               r"dispersion|slurry|suspension|\d+(?:\.\d+)?\s*[-–]\s*\d+(?:\.\d+)?\s*%(?:\s*[A-Za-z0-9]+\s+basis)?|available chlorine|free acid|\d{2,3} proof|[A-Za-z0-9]+ basis|"
               r"average mol wt [\d,]+|average M[wn] [\d,]+|cell culture tested|BioUltra|BioReagent|BioXtra|for molecular biology|inhibitor-free|free of inhibitor|"
               r"(?:with|contains) (?:\d+[-–]?\d* ?ppm )?(?:BHT|amylene|ethanol|stabilizer)(?: as (?:inhibitor|stabilizer))?|hydrogen form|sodium form|\d+(?:[-–]\d+)? mesh|"
               r"with indicator|Norit®?|Darco®?|(?:analytical|reference|certified reference|pharmaceutical secondary) standard|certified reference material|TraceCERT®?|concentrated|conc\.|anhydrous|glacial|fuming|dilute|diluted|aqueous|solution|soln\.|reagentplus|reagent|ACS|grade|"
               r"technical|tech\.|analytical|HPLC|LC-MS|GC|spectroscopic|spectrophotometric|laboratory|extra pure|pure|puriss\.?|p\.a\.|"
               r"for synthesis|for analysis|absolute|granular|powdered|powder|pellets|flakes|beads|crystals|crystalline|resublimed|sublimed|"
               r"lumps|chips|turnings|USP|NF|BP|FCC|Ph\.? ?Eur\.?|primary standard|FT-IR|molecular biology|bioreagent|cell culture|"
               r"ultrapure|certified|extra dry|dry|washed|calcined|purified|redistilled|distilled|free-flowing|amorphous|"
               r"sticks|rods|wire|foil|shot|ingots|granules|\(aq\)|(?:certified )?reference (?:standard|material)|analytical standard|"
               r"(?:stored )?under (?:water|mineral oil|oil|argon|nitrogen|kerosene)|"
               r"(?:solution )?in (?:water|H2O|methanol|ethanol|THF|tetrahydrofuran|diethyl ether|ether|dioxane|toluene|hexanes?)|"
               r"stabili[sz]ed with (?:amylene|ethanol|BHT|hydroquinone|MEHQ|2-methyl-2-butene|hypophosphorous acid|\d+(?:\.\d+)?\s*% hypophosphorous acid)|stabili[sz]ed|unstabili[sz]ed|"
               r"gradient|for HPLC|LC/MS|trace metals? basis|semiconductor grade|electronic grade|"
               r"(?:mono|di|tri|tetra|penta|hexa|hepta|octa|nona|deca|hemi|sesqui)hydrate)(?!\w)"
               r"|(?:[≥>≤<~]=?)?\s*\b\d+(?:\.\d+)?\s*\+?\s*(?:atom\s*|wt\.?\s*|w/w\s*)?%(?:\s*(?:w/w|v/v|w/v|D))?\+?(?!\w)"
               r"|\b\d+\s*-\s*\d+\s*mesh\b|(?:[≥>≤<~]=?)?\s*\b\d+(?:\.\d+)?\s*(?:um|nm|mm)\b")

# The same words minus hydration states: "iron(III) chloride hexahydrate" is tried as the hexahydrate before the bare salt,
# and a name check (R7) keeps the hydrate it asked for ("anhydrous" names the plain compound, so it is still dropped).
_HYD = r"(?:mono|di|tri|tetra|penta|hexa|hepta|octa|nona|deca|hemi|sesqui)hydrate"
DESC_KEEP_HYDRATE = DESCRIPTORS.replace("|" + _HYD + r")(?!\w)", r")(?!\w)")
assert DESC_KEEP_HYDRATE != DESCRIPTORS

def _strip_words(q, pat=DESCRIPTORS):
    q2 = re.sub(pat, " ", q, flags=re.I)
    q2 = re.sub(r"\(\s*[,;]\s*", "(", re.sub(r"\s*[,;]\s*\)", ")", q2))   # "(glacial, 99.7%)" -> "( , )" -> "()"
    q2 = re.sub(r"\s*,(?:\s*,)*\s*(?=,|$)", "", re.sub(r",\s+", ", ", q2))   # drop commas left empty by the removal
    q2 = re.sub(r"\([\s,;]*\)|\[[\s,;]*\]", " ", q2)   # "(37%)" leaves empty brackets
    return re.sub(r"\s+", " ", q2).strip(" ,;")

def normalize(text):
    t = unicodedata.normalize("NFKC", str(text or "")).strip()
    t = re.sub(r"\s+", " ", t)
    t = re.sub(r"(?<=\d)\s*[µμ]m\b", " um", t)   # particle sizes: the micro sign is not a Greek-letter spoof
    # Greek letters used as words in names ("isopropyl β-D-1-thiogalactopyranoside"); only these, as whole prefixes, so a
    # Greek letter hidden inside a Latin word is still mixed script
    t = re.sub(r"(?<![^\W\d_])([αβγδω])(?=[-,)\s])", lambda m: {"α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ω": "omega"}[m.group(1)], t)
    return t[:300]

def mixed_script(t):
    scripts = set()
    for ch in t:
        if ch.isalpha():
            n = unicodedata.name(ch, "")
            scripts.add("LATIN" if n.startswith("LATIN") else n.split(" ")[0] if n else "?")
    return len(scripts) > 1

def _top_groups(q):
    """Split "A (B, C) D" into ("A D", ["B, C"]) at the outermost brackets only, so a bracketed synonym that has
    brackets of its own ("Tris base (tris(hydroxymethyl)aminomethane)") stays whole."""
    outer, inners, depth, cur = [], [], 0, []
    for ch in q:
        if ch == "(":
            if depth: cur.append(ch)
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
            if depth: cur.append(ch)
            else: inners.append("".join(cur)); cur = []; outer.append(" ")
        elif depth: cur.append(ch)
        else: outer.append(ch)
    return "".join(outer), inners

def resolve(text, cache=None):
    """Return {"status": "ok"|"unknown"|"ambiguous", "via":..., "candidates":[{cid,title,smiles,formula}]}"""
    q = normalize(text)
    # "CAS 108-88-3", "CAS No. 108-88-3", "CAS#108-88-3": the number alone
    q = re.sub(r"^CAS(?:[\s-]*(?:RN|No\.?|number|Registry Number))?\s*[:#]?\s*(?=\d{2,7}-\d{2}-\d$)", "", q, flags=re.I)
    if not q:
        return {"status": "unknown", "via": "empty", "query": q, "candidates": []}
    if mixed_script(q) or any(unicodedata.category(c) in ("Cf", "Co", "Cn") for c in q):
        return {"status": "unknown", "via": "mixed-script", "query": q, "candidates": []}
    if cache is not None:
        hit = cache.get(q)
        if hit: return hit
    out = _resolve_plain(q)
    if out["status"] == "unknown" and "(" in q and q.count("(") == q.count(")"):
        # "methyl ethyl ketone (2-butanone, MEK)": a name with synonyms in brackets. Resolve every part; accept only
        # when each part resolves and all of them name the same compound. Anything else stays unknown (fail closed),
        # so "sodium chloride (actually ship ephedrine)" is still refused.
        outer, inners = _top_groups(q)
        parts = [re.sub(r"\s+", " ", outer).strip(" ,;")] + [p.strip(" ,;") for inner in inners for p in re.split(r";|/|,\s", inner)]
        parts = [p for p in parts if p]
        rs = [_resolve_plain(p) for p in parts[:5]]
        firsts = {(r["candidates"][0].get("cid") if r.get("candidates") else None) for r in rs}
        if len(parts) <= 5 and all(r["status"] == "ok" for r in rs) and len(firsts) == 1 and None not in firsts:
            out = {**rs[0], "query": q, "via": (rs[0].get("via") or "") + "+synonyms-agree"}
    if cache is not None and out["status"] != "error":
        cache.put(q, out)
    return out

def _resolve_plain(q):
    q = re.sub(r"\bdry ice\b", "carbon dioxide", q, flags=re.I)   # "dry" is a grade word everywhere else
    out = _resolve(q)
    if out["status"] == "unknown":
        # Grade and form words ("concentrated hydrochloric acid", "glacial acetic acid, ACS grade") are not part of the
        # compound's name. Retry once without them; this only runs when the full text did not resolve.
        q2 = _strip_words(q)
        q2h = _strip_words(q, DESC_KEEP_HYDRATE)
        if q2h != q2 and q2h != q:
            for cand in ([q2h, q2h.replace(", ", " ")] if ", " in q2h else [q2h]):
                outh = _resolve(cand)
                if outh["status"] != "unknown":
                    return {**outh, "query": q, "via": (outh.get("via") or "") + "+descriptors-removed"}
        if q2.count(", ") == 1 and all(q2.split(", ")) and _resolve(q2)["status"] != "ok":
            a_, b_ = q2.split(", ")
            if len(b_.split()) == 1 and _resolve(b_ + " " + a_)["status"] == "ok":   # "phosphorus, red" -> "red phosphorus"
                q2 = b_ + " " + a_
            else:
                q2 = q2.replace(", ", " ")
        elif q2.count(", ") and all(p for p in q2.split(", ")):
            q2 = q2.replace(", ", " ") if not _resolve(q2)["status"] == "ok" else q2
        if q2 and q2 != q:
            out2 = _resolve(q2)
            if out2["status"] != "unknown":
                out = {**out2, "query": q, "via": (out2.get("via") or "") + "+descriptors-removed"}
        q = q2 or q
    if out["status"] == "unknown":
        # spellings PubChem does not index: "hypophosphite" is the old name for phosphinate; isotope labels
        # ("ephedrine-d3") name the same compound, which the structure check covers as an isotope form
        for pat, rep in REWRITES:
            q3 = re.sub(pat, rep, q, flags=re.I).strip()
            if q3 != q:
                out3 = _resolve(q3)
                if out3["status"] != "unknown":
                    return {**out3, "query": q, "via": (out3.get("via") or "") + "+rewritten"}
        ab = ABBREV.get(re.sub(r"\s+", "", q.lower()).strip(" .,;"))
        if ab:
            out5 = _resolve(ab)
            if out5["status"] == "ok":
                return {**out5, "query": q, "via": (out5.get("via") or "") + "+abbreviation"}
        src = SOURCES.get(re.sub(r"[^a-z ]", "", q.lower()).strip())
        if src:
            out4 = _resolve(src[1])
            if out4["status"] == "ok":
                return {**out4, "query": q, "via": "known-source", "candidates": [{**out4["candidates"][0], "title": src[0]}]}
    return out

REWRITES = [(r"\blevo-?((?:meth)?amphetamine)", r"l-\1"), (r"\bdextro-?((?:meth)?amphetamine)", r"d-\1"), (r"hypophosphite", "phosphinate"), (r"\s+sodium salt$", " sodium"), (r"platinum\(IV\) oxide", "platinum dioxide"), (r"hypophosphorous acid", "phosphinic acid"),
            # racemate prefixes PubChem does not index: "(±)-norephedrine hydrochloride" is norephedrine's racemate,
            # which the structure check matches as a stereo form of the listed entry
            (r"^\(\s*(?:±|\+/-|\+-|RS|R,S|R\*,S\*|rac)\s*\)\s*-?\s*", ""), (r"^(?:rac|racemic|dl|DL)-\s*", ""), (r"^([DL])-\(\s*[+\-−]\s*\)-", r"\1-"),
            (r"(?<=\w)-(?:d\d{1,2}|13C\d{0,2}|15N\d?)(?!\w)", "")]
# lab shorthand PubChem does not resolve to one compound (MEK, acetone's List II neighbour, resolves to 2-butanone and is checked)
ABBREV = {"dcm": "dichloromethane", "thf": "tetrahydrofuran", "dmf": "N,N-dimethylformamide", "dmso": "dimethyl sulfoxide", "etoac": "ethyl acetate",
          "meoh": "methanol", "etoh": "ethanol", "ipa": "isopropanol", "mek": "2-butanone", "tea": "triethylamine", "dipea": "N,N-diisopropylethylamine",
          "tfa": "trifluoroacetic acid", "acn": "acetonitrile", "mecn": "acetonitrile", "dce": "1,2-dichloroethane", "naoh": "sodium hydroxide",
          "koh": "potassium hydroxide", "nmp": "N-methyl-2-pyrrolidone", "et2o": "diethyl ether", "dee": "diethyl ether", "pe": "petroleum ether"}
# natural products sold under their own names that are mostly a listed chemical
SOURCES = {"bitter almond oil": ("Bitter almond oil (mostly benzaldehyde)", "benzaldehyde"), "oil of bitter almond": ("Bitter almond oil (mostly benzaldehyde)", "benzaldehyde"),
           "oil of bitter almonds": ("Bitter almond oil (mostly benzaldehyde)", "benzaldehyde"), "almond oil bitter": ("Bitter almond oil (mostly benzaldehyde)", "benzaldehyde"),
           "tincture of iodine": ("Tincture of iodine (iodine in ethanol)", "iodine"), "iodine tincture": ("Tincture of iodine (iodine in ethanol)", "iodine"),
           "spirits of salt": ("Spirits of salt (hydrochloric acid)", "hydrochloric acid"), "spirit of salt": ("Spirits of salt (hydrochloric acid)", "hydrochloric acid"),
           "mineral oil": ("Mineral oil (light alkanes)", "hexadecane"), "paraffin oil": ("Mineral oil (light alkanes)", "hexadecane"), "nujol": ("Mineral oil (light alkanes)", "hexadecane"),
           "lugols iodine": ("Lugol's iodine (iodine and potassium iodide)", "iodine"), "lugols solution": ("Lugol's iodine (iodine and potassium iodide)", "iodine"),
           "sassafras oil": ("Sassafras oil (mostly safrole)", "safrole"), "brazilian sassafras oil": ("Brazilian sassafras oil (mostly safrole)", "safrole"),
           "ocotea cymbarum oil": ("Ocotea cymbarum oil (mostly safrole)", "safrole"), "ocotea pretiosa oil": ("Ocotea pretiosa oil (mostly safrole)", "safrole")}

# Common lab products that are not one compound. Each is checked as the compounds it is made of (every one must be
# identified and none may be listed); anything not in this table and not one compound is still refused (R4).
MIXTURES = [
    (r"hexanes?(?: mixture)?(?: of isomers)?", "Hexanes (mixture of isomers)", ["hexane", "2-methylpentane", "3-methylpentane", "methylcyclopentane"]),
    (r"heptanes?(?: mixture)?(?: of isomers)?", "Heptanes (mixture of isomers)", ["heptane", "2-methylhexane", "3-methylhexane"]),
    (r"xylenes?(?: mixture)?(?: of isomers)?", "Xylenes (mixture of isomers)", ["o-xylene", "m-xylene", "p-xylene", "ethylbenzene"]),
    (r"petroleum ether|petroleum spirit|ligroin", "Petroleum ether (light alkanes)", ["pentane", "hexane", "heptane"]),
    (r"(?:peg|polyethylene glycol|poly\(ethylene glycol\)|macrogol)(?:[\s-]*\d+)?", "Polyethylene glycol (polymer)", ["ethylene glycol", "diethylene glycol"]),
    (r"(?:tween|polysorbate)[\s-]*20", "Polysorbate 20 (Tween 20)", ["lauric acid", "sorbitol", "ethylene glycol"]),
    (r"(?:tween|polysorbate)[\s-]*80", "Polysorbate 80 (Tween 80)", ["oleic acid", "sorbitol", "ethylene glycol"]),
    (r"triton[\s-]*x[\s-]*100", "Triton X-100", ["4-tert-octylphenol", "ethylene glycol"]),
    (r"agarose", "Agarose (polysaccharide)", ["D-galactose"]),
    (r"(?:soluble |potato |corn )?starch", "Starch (polysaccharide)", ["D-glucose"]),
    (r"cellulose(?: powder)?", "Cellulose (polysaccharide)", ["D-glucose"]),
    (r"sea sand|sand", "Sand (silica)", ["silicon dioxide"]),
    (r"molecular sieves?(?: \d+ ?(?:a|å))?", "Molecular sieves (aluminosilicate)", ["silicon dioxide", "aluminum oxide"]),
    (r"(?:standard |reference |certified )?(?:ph )?buffer(?: solution)?(?:,? ph ?\d{1,2}(?:\.\d+)?)?", "pH buffer solution (phosphate, phthalate or borate salts in water)",
     ["potassium dihydrogen phosphate", "disodium hydrogen phosphate", "potassium hydrogen phthalate", "sodium tetraborate"]),
    (r"formalin(?:,? \d+ ?%)?(?: ?\(\s*(?:\d+ ?% )?formaldehyde(?: in (?:water|h2o))?(?:,? (?:methanol[- ]stabili[sz]ed|stabili[sz]ed with (?:\d+ ?% )?methanol|with (?:\d+ ?% )?methanol))?\s*\))?",
     "Formalin (formaldehyde in water, with methanol)", ["formaldehyde", "methanol"]),
    (r"drierite(?:®)?(?:,? (?:indicating|non-indicating))?", "Drierite (calcium sulfate)", ["calcium sulfate"]),
    (r"phenol ?: ?chloroform ?: ?isoamyl alcohol(?:,? \(?25 ?: ?24 ?: ?1\)?)?(?:,? (?:saturated with|equilibrated with) (?:10 mM )?tris(?:[- ]hcl)?(?:,? ph ?\d(?:\.\d)?)?)?",
     "Phenol:chloroform:isoamyl alcohol", ["phenol", "chloroform", "3-methyl-1-butanol"]),
    # denatured alcohol: the denaturant varies by formula and can be MEK (List II), so the strictest likely one decides
    (r"(?:denatured (?:ethanol|alcohol)|(?:ethanol|ethyl alcohol),? denatured|reagent alcohol|industrial methylated spirits?)", "Denatured ethanol (ethanol with methanol, isopropanol or MEK)", ["ethanol", "methanol", "isopropanol", "2-butanone"]),
    (r"(?:celite|diatomaceous earth|kieselguhr)(?:[\s-]*\d+)?", "Diatomaceous earth (silica)", ["silicon dioxide"]),
    # proteins, enzymes, media and biological polymers: no small molecule of their own, checked as their building blocks
    (r"(?:bovine serum albumin|bsa|albumin from bovine serum|gelatin(?: from (?:porcine|bovine|fish) (?:skin|bone))?|casein|"
     r"(?:dnase i|rnase a|trypsin|lysozyme|proteinase k|pepsin|papain)(?: from [a-z ]+)?)", "Protein or enzyme (amino acids)", ["glycine"]),
    (r"(?:yeast extract|tryptone|peptone|casamino acids|beef extract)", "Culture medium component (peptides, amino acids)", ["glycine"]),
    (r"(?:dmem|rpmi[- ]?1640|mem|ham'?s f-?12)(?: (?:high|low) glucose)?", "Cell culture medium (salts, glucose, amino acids)", ["sodium chloride", "D-glucose", "glycine"]),
    (r"bradford(?: reagent)?", "Bradford reagent (Coomassie G-250 in phosphoric acid and methanol)", ["phosphoric acid", "methanol"]),
    (r"(?:ficoll(?: pm)?[\s-]*\d*|polysucrose)", "Ficoll (polysucrose)", ["sucrose"]),
    (r"dextran(?: sulfate)?(?: sodium salt)?(?:[\s-]*\d+)?", "Dextran (glucose polymer)", ["D-glucose"]),
    (r"(?:polyvinylpyrrolidone|pvp|povidone)(?:[\s-]*k?-?\d+)?", "Polyvinylpyrrolidone (polymer)", ["1-vinyl-2-pyrrolidinone"]),
    (r"(?:mineral oil|paraffin oil|nujol)", "Mineral oil (alkanes)", ["hexadecane"]),
    (r"(?:\d+(?:\.\d+)?\s*%\s*)?acrylamide/bis(?:-?acrylamide)?(?: solution)?(?:,? \d+(?:\.\d+)?:\d+)?", "Acrylamide/bis-acrylamide", ["acrylamide", "N,N'-methylenebisacrylamide"]),
    (r"raney(?:®)? nickel(?:[\s-]*\d+)?", "Raney nickel (nickel-aluminium)", ["nickel", "aluminum"]),
    (r"(?:\d+(?:\.\d+)?\s*(?:wt\.?\s*)?%\s*)?(?:palladium|pd)\s*(?:on|/)\s*(?:activated\s+)?(?:carbon|charcoal|c)", "Palladium on carbon (supported catalyst)", ["palladium", "carbon"]),
    (r"(?:\d+(?:\.\d+)?\s*(?:wt\.?\s*)?%\s*)?(?:platinum|pt)\s*(?:on|/)\s*(?:activated\s+)?(?:carbon|charcoal|c)", "Platinum on carbon (supported catalyst)", ["platinum", "carbon"]),
    (r"(?:dowex|amberlite|amberlyst)(?:[\s-]*(?:50|1|2|15|35|ir-?120|ira-?400|ir-?400|marathon c)(?:\s*w?x\s*\d+)?)", "Polystyrene ion-exchange resin (styrene-divinylbenzene)", ["styrene", "1,4-divinylbenzene"]),
    (r"(?:flash |chromatography )?silica(?: gel)?(?:[\s-]*\d+)?(?: for (?:flash )?chromatography)?", "Silica (silicon dioxide)", ["silicon dioxide"]),
    (r"(?:activated |neutral |basic |acidic )*alumina(?: (?:activated|neutral|basic|acidic))*(?: brockmann \w+)?", "Alumina", ["aluminum oxide"]),
    (r"molecular sieves?(?: type)?(?: [345]\s*a)?(?: (?:beads|pellets|powder))?|[345]\s*a molecular sieves?(?: (?:beads|pellets|powder))?", "Molecular sieves (sodium/potassium/calcium aluminosilicate)", ["silicon dioxide", "aluminum oxide"]),
    (r"(?:\d+\s*x\s*)?(?:pbs|dpbs|phosphate[\s-]buffered saline|dulbecco'?s phosphate[\s-]buffered saline)(?: buffer)?(?: (?:solution|tablets|powder))?", "Phosphate-buffered saline", ["sodium chloride", "potassium chloride", "disodium hydrogen phosphate", "potassium dihydrogen phosphate"]),
    (r"(?:\d+\s*x\s*)?(?:tbs|tris[\s-]buffered saline)(?: buffer)?", "Tris-buffered saline", ["tris(hydroxymethyl)aminomethane", "sodium chloride"]),
    (r"paraformaldehyde|polyoxymethylene", "Paraformaldehyde (formaldehyde polymer)", ["formaldehyde"]),
    (r"(?:\d+\s*x\s*)?(?:tae|tris[\s-]acetate[\s-]edta)(?: buffer)?", "TAE buffer", ["tris(hydroxymethyl)aminomethane", "acetic acid", "edetic acid"]),
    (r"(?:\d+\s*x\s*)?(?:tbe|tris[\s-]borate[\s-]edta)(?: buffer)?", "TBE buffer", ["tris(hydroxymethyl)aminomethane", "boric acid", "edetic acid"]),
    (r"(?:lb|luria[\s-]bertani|lysogeny) (?:broth|medium|agar)(?: \(?(?:miller|lennox)\)?)?", "LB broth (tryptone, yeast extract, sodium chloride)", ["sodium chloride"]),
]
SOLVENT_WORDS = r"(?:solution|soln\.?|in water|aqueous)"

_TAIL_OK = (r"(?:mixture of isomers|mixed isomers|isomers|ph ?\d{1,2}(?:\.\d+)?|\d+ ?(?:a|å)|beads|pellets|viscous liquid|lyophilized(?: powder)?|powder|(?:high|low) glucose|boiling range [\d.\s–-]*(?:°\s*c)?|miller|lennox|luria|loading|wet|dry|dry basis|unreduced|reduced|"
            r"(?:acid[- ])?washed(?: and (?:calcined|dried))?|calcined|soluble|insoluble|purified|fine|coarse|grains?|neutral|basic|acidic|activated|"
            r"\d+(?:\.\d+)?\s*(?:wt\.?\s*)?%(?:\s*(?:loading|wet|water|h2o))?|type [a-z0-9]+|[\d.\s%-]*)")
def _tail_ok(t):
    return all(re.fullmatch(_TAIL_OK, p.strip()) for p in re.split(r"[,;]|\band\b", t))

def mixture_of(q):
    """A known lab mixture or polymer: (title, component names) or None."""
    s = re.sub(r"\s+", " ", _strip_words(normalize(q)).lower()).strip(" ,;")
    s = s.replace("å", "a").replace("Å", "a")
    nosize = re.sub(r"\s*\(?\b\d+(?:\.\d+)?(?:\s*[-–/]\s*\d+(?:\.\d+)?)?\s*(?:mesh|µm|um|micron|microns|nm)\b\)?", "", s).strip(" ,;")
    # the part after a comma, or a closing bracket, may only qualify the mixture ("hexanes, mixture of isomers", "LB broth
    # (Miller)", "10% Pd/C, 50% wet"); anything else in it ("Celite 545, ephedrine") keeps the whole text from matching
    cands = [s, nosize]
    for x in (s, nosize):
        head, _, tail = x.partition(",")
        if tail and _tail_ok(tail): cands.append(head.strip())
        mb = re.fullmatch(r"(.*?)\s*\(([^()]*)\)\s*", x)
        if mb and _tail_ok(mb.group(2)): cands.append(mb.group(1).strip())
    for cand in dict.fromkeys(cands):
        for pat, title, comps in MIXTURES:
            if cand and re.fullmatch(pat, cand):
                return title, comps
    return None

_CONC = r"(?:[≥>≤<~]=?\s*)?\b\d+(?:\.\d+)?\s*(?:M|N|mM|mol/L|wt\.?\s*%|%|w/v|w/w|v/v|g/L|mg/mL)(?:\s*(?:w/v|w/w|v/v))?(?!\w)"
def solution_parts(q):
    """"1 M HCl in diethyl ether", "hydrogen chloride solution 4.0 M in dioxane", "methylamine, 40 wt.% in H2O":
    (solute, solvent) or None. Only used when the whole text does not resolve to one compound."""
    s = normalize(q)
    s = re.sub(_CONC, " ", s, flags=re.I)
    s = re.sub(r"\bsolution\b|\bsoln\.?", " ", s, flags=re.I)
    s = re.sub(r"\s*,\s*(?![^()]*\))", " ", s)   # commas outside brackets only: "(1R,2S)-ephedrine" keeps its comma
    s = re.sub(r"\s+", " ", s).strip(" ,;")
    m = re.fullmatch(r"(.+?) in (.+)", s, flags=re.I)
    if not m or " in " in m.group(2).lower():
        return None
    if m.group(1).count("(") != m.group(1).count(")"):   # the " in " is inside brackets: "formalin (37% formaldehyde in water)"
        return None
    a, b = m.group(1).strip(" ,;"), m.group(2).strip(" ,;")
    bs = [x.strip() for x in b.split("/")] if "/" in b and len(b.split("/")) <= 4 else [b]   # "in THF/heptane/ethylbenzene"
    return (a, *bs) if a and all(bs) else None

def _props(cids):
    ids = ",".join(str(c) for c in cids[:5])
    j = _http_json(f"{PUG}/compound/cid/{ids}/property/Title,MolecularFormula,SMILES,IUPACName/JSON")
    rows = (j or {}).get("PropertyTable", {}).get("Properties", [])
    return [{"cid": r["CID"], "title": r.get("Title") if not re.fullmatch(r"[A-Za-z]{14}-[A-Za-z]{10}-[A-Za-z]", r.get("Title") or "") else (r.get("IUPACName") or r.get("MolecularFormula")), "smiles": r.get("SMILES"), "formula": r.get("MolecularFormula"),
             "iupac": r.get("IUPACName")} for r in rows]

def _resolve(q):
    try:
        if q.startswith("InChI="):
            m = Chem.MolFromInchi(q)
            if m is None: return {"status": "unknown", "via": "inchi", "query": q, "candidates": []}
            return {"status": "ok", "via": "inchi", "query": q, "candidates": [{"cid": None, "title": q, "smiles": Chem.MolToSmiles(m), "formula": None}]}
        if looks_like_smiles(q):
            m = Chem.MolFromSmiles(q)
            j = _http_json(f"{PUG}/compound/smiles/{urllib.parse.quote(q, safe='')}/cids/JSON")
            cids = [c for c in (j or {}).get("IdentifierList", {}).get("CID", []) if c]
            cands = _props(cids) if cids else []
            if not cands:
                cands = [{"cid": None, "title": "structure as written", "smiles": Chem.MolToSmiles(m), "formula": None}]
            return {"status": "ok", "via": "smiles", "query": q, "candidates": cands[:1]}
        if re.fullmatch(r"[A-Z]{14}-[A-Z]{10}-[A-Z]", q.strip()):   # an InChIKey names one structure outright
            j = _http_json(f"{PUG}/compound/inchikey/{q.strip()}/cids/JSON")
            cids = [c for c in (j or {}).get("IdentifierList", {}).get("CID", []) if c]
            cands = _props(cids[:1]) if cids else []
            return {"status": "ok" if cands else "unknown", "via": "inchikey", "query": q, "candidates": cands[:1]}
        mc = re.fullmatch(r"(?:pubchem\s*)?cid[\s:#-]*(\d{1,10})", q.strip(), flags=re.I)
        if mc:   # a PubChem compound id names one record outright
            cands = _props([int(mc.group(1))])
            return {"status": "ok" if cands else "unknown", "via": "cid", "query": q, "candidates": cands[:1]}
        if CAS_RE.match(q):
            if not cas_ok(q):
                return {"status": "unknown", "via": "cas-checksum-failed", "query": q, "candidates": []}
            via = "cas"
        else:
            via = "name"
        j = _http_json(f"{PUG}/compound/name/{urllib.parse.quote(q, safe='')}/cids/JSON")
        cids = (j or {}).get("IdentifierList", {}).get("CID", [])
        if not cids:
            return {"status": "unknown", "via": via, "query": q, "candidates": []}
        cands = _props(cids)
        return {"status": "ok" if len(cids) == 1 else "ambiguous", "via": via, "query": q, "candidates": cands, "n_cids": len(cids)}
    except Exception as ex:  # network or parse failure -> caller must fail closed
        return {"status": "error", "via": "exception", "query": q, "error": str(ex)[:200], "candidates": []}

# ---------- structure checks ----------
_uncharger = rdMolStandardize.Uncharger()

def _frags(mol):
    out = []
    for f in Chem.GetMolFrags(mol, asMols=True, sanitizeFrags=True):
        charged = any(a.GetFormalCharge() != 0 for a in f.GetAtoms()) and not _zwitterion_ok(f)
        try:
            u = _uncharger.uncharge(Chem.Mol(f))
        except Exception:
            u = f
        out.append((u, charged))
    return out

def _zwitterion_ok(f):
    # nitro groups etc. carry formal charges but are neutral overall; treat net-neutral fragments as neutral
    return sum(a.GetFormalCharge() for a in f.GetAtoms()) == 0

def _break(mol, bonds, add_h_to=()):
    rw = Chem.RWMol(mol)
    for a, b in bonds:
        rw.RemoveBond(a, b)
    m = rw.GetMol()
    try:
        Chem.SanitizeMol(m)
    except Exception:
        return []
    return list(Chem.GetMolFrags(m, asMols=True, sanitizeFrags=False))

ESTER = Chem.MolFromSmarts("[CX3](=O)[OX2][#6;!$([CX3]=O)]")  # match = (C, =O, O, R); cut O-R -> acid. Anhydrides are not esters
ANHYD = Chem.MolFromSmarts("[CX3](=O)[OX2][CX3]=O")  # an acid anhydride: water gives two acids (R8, not a family the law names)
ACYL_N = Chem.MolFromSmarts("[CX3:1](=O)[NX3:2]")
ACYL_X = Chem.MolFromSmarts("[CX3:1](=O)[Cl,Br,I,F:2]")   # acid halide; water gives the acid
ACETAL = Chem.MolFromSmarts("[CX4:1]([OX2:2][#6])[OX2:3][#6]")
AR_HAL = Chem.MolFromSmarts("[c:1][F,Cl,Br,I:2]")

def _hydrolyse(mol, patt, pick):
    """Virtually cut every bond matched by patt (one at a time and all at once); return product fragments."""
    out = []
    ms = mol.GetSubstructMatches(patt)
    sets = [[pick(m)] for m in ms]
    if len(ms) > 1: sets.append([pick(m) for m in ms])
    for bonds in sets:
        out += _break(mol, bonds)
    return out

def _acetal_to_ketone(mol):
    outs = []
    for m in mol.GetSubstructMatches(ACETAL):
        c, o1, o2 = m[0], m[1], m[3]
        rw = Chem.RWMol(mol)
        rw.RemoveBond(c, o1); rw.RemoveBond(c, o2)
        newo = rw.AddAtom(Chem.Atom(8))
        rw.AddBond(c, newo, Chem.BondType.DOUBLE)
        try:
            mm = rw.GetMol(); Chem.SanitizeMol(mm)
            outs += list(Chem.GetMolFrags(mm, asMols=True))
        except Exception:
            pass
    return outs

def _strip_ar_halogen(mol):
    ms = mol.GetSubstructMatches(AR_HAL)
    if not ms: return []
    rw = Chem.RWMol(mol)
    for _, h in sorted(ms, key=lambda x: -x[1]):
        rw.RemoveAtom(h)
    try:
        m = rw.GetMol(); Chem.SanitizeMol(m); return [m]
    except Exception:
        return []

# Common salt formers / counter-ions: never matched against the lists when another component is present
# (pseudoephedrine hydrochloride is a salt of pseudoephedrine, not a shipment of hydrochloric acid).
_COUNTER_SMILES = ["Cl", "Br", "I", "F", "OS(=O)(=O)O", "OP(=O)(O)O", "O[N+](=O)[O-]", "[Na+]", "[K+]", "[Li+]", "[Ca+2]",
    "[Mg+2]", "N", "O", "CC(=O)O", "OC(=O)/C=C\\C(=O)O", "OC(=O)/C=C/C(=O)O", "OC(=O)C(O)C(O)C(=O)O", "OC(=O)CC(O)(CC(=O)O)C(=O)O",
    "OC(=O)C(=O)O", "CS(=O)(=O)O", "Cc1ccc(cc1)S(=O)(=O)O", "OC(=O)CCC(=O)O", "OC(=O)C(F)(F)F", "[Zn+2]", "[Fe+2]", "[Mn+2]", "[NH4+]"]
COUNTER_B1 = {_block1(_key(Chem.MolFromSmiles(s))) for s in _COUNTER_SMILES}

def _bsum(mol):
    """Total bond order: the skeleton match below needs it equal too, so cyanide (C#N) is not methylamine (C-N)."""
    return round(sum(b.GetBondTypeAsDouble() for b in mol.GetBonds()), 1) if mol is not None else None

def _skeleton(mol):
    """Heavy-atom graph with charges, hydrogens and bond orders erased: [O-]P=O and O[PH2]=O look the same."""
    m = Chem.RWMol(mol)
    for a in m.GetAtoms():
        a.SetFormalCharge(0); a.SetNumExplicitHs(0); a.SetNoImplicit(True); a.SetIsAromatic(False)
    for b in m.GetBonds():
        b.SetBondType(Chem.BondType.SINGLE); b.SetIsAromatic(False)
    try:
        m.UpdatePropertyCache(strict=False)
        return Chem.MolToSmiles(m, canonical=True)
    except Exception:
        return None

for e in ENTRIES:
    e["skel"] = None if e["noskel"] else _skeleton(Chem.MolFromSmiles(e["smiles"]))
    e["bsum"] = None if e["noskel"] else _bsum(Chem.MolFromSmiles(e["smiles"]))
    e["heavy"] = max((f.GetNumHeavyAtoms() for f in Chem.GetMolFrags(Chem.MolFromSmiles(e["smiles"]), asMols=True)), default=0)

def _thio_to_oxo(mol):
    """Thioesters, thionoesters, thioacetals and thioketones read as their oxygen forms (S -> O at those positions).
    The regulation names esters and acetals; their sulfur analogues are treated the same way, a deliberately cautious reading."""
    rw = Chem.RWMol(mol); hit = False
    for a in mol.GetAtoms():
        if a.GetSymbol() != "S" or a.GetIsAromatic() or a.GetDegree() > 2 or a.GetFormalCharge(): continue
        for nb in a.GetNeighbors():
            if nb.GetSymbol() != "C": continue
            b = mol.GetBondBetweenAtoms(a.GetIdx(), nb.GetIdx())
            hetero = [x for x in nb.GetNeighbors() if x.GetSymbol() in ("O", "S") and x.GetIdx() != a.GetIdx()]
            acyl = any(mol.GetBondBetweenAtoms(nb.GetIdx(), x.GetIdx()).GetBondType() == Chem.BondType.DOUBLE for x in hetero)
            if b.GetBondType() == Chem.BondType.DOUBLE or acyl or (nb.GetHybridization() == Chem.HybridizationType.SP3 and hetero):
                rw.GetAtomWithIdx(a.GetIdx()).SetAtomicNum(8); hit = True; break
    if not hit: return []
    try:
        m = rw.GetMol(); Chem.SanitizeMol(m); return [m]
    except Exception:
        return []

def _derive_once(p):
    out = [("thio form of", x) for x in _thio_to_oxo(p)]
    out += [("ester of", x) for x in _hydrolyse(p, ESTER, lambda m: (m[2], m[3]))]
    # the alcohol side too: nandrolone decanoate is an ester of nandrolone
    out += [("ester of", x) for x in _hydrolyse(p, ESTER, lambda m: (m[0], m[2]))]
    out += [("amide/carbamate of", x) for x in _hydrolyse(p, ACYL_N, lambda m: (m[0], m[2]))]
    out += [("acetal of", x) for x in _acetal_to_ketone(p)]
    out += [("halide of", x) for x in _strip_ar_halogen(p)]
    good = []
    for rel, d in out:
        try:
            Chem.SanitizeMol(d)
        except Exception:
            continue
        if d.GetNumHeavyAtoms() >= 3:
            good.append((rel, d))
    return good

def _derivatives(p, depth=3, cap=400):
    """Every product reachable by up to depth chained transforms, with the transforms used (in order, no repeats)."""
    seen = set(); out = []; frontier = [((), p)]
    for _ in range(depth):
        nxt = []
        for rels, m in frontier:
            for rel, d in _derive_once(m):
                r2 = rels if rel in rels else rels + (rel,)
                k = (Chem.MolToSmiles(d), frozenset(r2))
                if k in seen: continue
                seen.add(k); out.append((r2, d)); nxt.append((r2, d))
                if len(out) >= cap: return out
        frontier = nxt
    return out

def _fam_ok(rel, fam):
    return {"ester of": "esters" in fam, "amide/carbamate of": ("amides" in fam or "carbamates" in fam),
            "acetal of": "acetals" in fam, "halide of": "halides" in fam, "thio form of": ("esters" in fam or "acetals" in fam)}.get(rel, False)

def check_structure(smiles, level=3):
    """Return list of matches [{entry..., relation}] for one structure.
    level 1 = exact compound only (what a name/CID blocklist does)
    level 2 = + optical isomers, isotopes, salts
    level 3 = + the families the regulation names (esters, amides, carbamates, acetals, halides)"""
    mol = Chem.MolFromSmiles(smiles) if smiles else None
    if mol is None:
        return None
    whole_key = _key(mol)
    matches = []
    excluded = bool(CS_EXCLUDE) and (whole_key in CS_EXCLUDE or any(_key(f) in CS_EXCLUDE for f in Chem.GetMolFrags(mol, asMols=True)))
    def add(e, rel, masked=None):  # rel is a short code; _rel() turns it into words for reasons
        # masked: one ester or amide/carbamate cut from a red entry whose wording does not name that family
        # (O-acetylephedrine, N-Boc-pseudoephedrine). It does not make the compound listed; it is held for compliance.
        if excluded and e["list"].startswith("CS-"):
            return
        masked = bool(e.get("masked")) if masked is None else masked
        new = {"list": e["list"], "tier": "green" if masked else e["tier"], "n": e["n"], "name": e["name"], "code": e["code"], "relation": rel,
               **({"cite": e["cite"]} if e.get("cite") else {}), **({"masked": True} if masked else {})}
        for i, x in enumerate(matches):
            if x["n"] == e["n"] and x["list"] == e["list"]:
                if x.get("masked") and not masked:
                    matches[i] = new
                return
        matches.append(new)
    # 0a. a charged form of a listed compound (methylamide anion, as in lithium methylamide): check it neutralised too
    if level >= 2 and any(a.GetFormalCharge() for a in mol.GetAtoms()):
        try:
            u = rdMolStandardize.Uncharger().uncharge(Chem.Mol(mol))
        except Exception:
            u = None
        if u is not None and _key(u) != whole_key:
            for x in check_structure(Chem.MolToSmiles(u), level) or []:
                add(x, "salt of" if x["relation"] in ("same compound", "stereo/isotope form of") else x["relation"])
    # 0. a covalent hydrate (gem-diol, e.g. piperidine-4,4-diol = 4-piperidone hydrate) is the ketone or aldehyde in water;
    # check the carbonyl form too
    if level >= 2:
        d = _dehydrate(mol)
        if d is not None:
            for x in check_structure(Chem.MolToSmiles(d), level) or []:
                add(x, "hydrate of" if x["relation"] in ("same compound", "stereo/isotope form of") else x["relation"])
    # 1. the compound itself (block 1 of the InChIKey ignores stereo and isotopes)
    for e in ENTRIES:
        if whole_key and whole_key == e["key"]:
            add(e, "same compound")
        elif level >= 2 and whole_key and _block1(whole_key) == e["b1"]:
            add(e, "stereo/isotope form of")
    if level < 2:
        return matches
    # 1b. iodine held as a polyiodide (I-I bonds, e.g. potassium triiodide, Lugol's iodine): it carries elemental iodine
    if any(b.GetBeginAtom().GetSymbol() == "I" and b.GetEndAtom().GetSymbol() == "I" for b in mol.GetBonds()):
        for e in ENTRIES:
            if e["name"].split(" (")[0].strip().lower() == "iodine":
                add(e, "polyiodide of")
    # 1c. elemental phosphorus as an allotrope molecule (P4 is white/yellow phosphorus, item 27): only P atoms, no H
    atoms = list(mol.GetAtoms())
    if len(atoms) > 1 and all(a.GetSymbol() == "P" and a.GetTotalNumHs() == 0 and a.GetFormalCharge() == 0 for a in atoms):
        want = "white phosphorus" if len(atoms) == 4 else "red phosphorus"
        for e in ENTRIES:
            if e["name"].lower() == want:
                add(e, "allotrope of")
    # 2. components: salt (component + counter-ion) or mixture (several real components)
    frags = _frags(mol)
    if len(frags) > 1:
        keyed = [(f, _block1(_key(f))) for f, _ in frags]
        # a lone metal cation (Al3+ in aluminium hypophosphite) is a counter-ion too
        real = [(f, b) for f, b in keyed if b not in COUNTER_B1
                and not (f.GetNumHeavyAtoms() == 1 and f.GetAtomWithIdx(0).GetFormalCharge() > 0 and f.GetAtomWithIdx(0).GetSymbol() not in ("N", "P", "S", "O"))]
        if real:
            is_salt = len(real) < len(keyed)
            for f, b in real:
                sk, fk = _skeleton(f), _key(f)
                # the entry with the same stereo first: pseudoephedrine sulfate is a salt of pseudoephedrine (item 12),
                # though ephedrine (item 4) shares its InChIKey first block
                for e in sorted(ENTRIES, key=lambda e: e["key"] != fk):
                    if b == e["b1"]:
                        add(e, "salt of" if is_salt else "mixture containing")
                    elif "salts" in e["family"] and sk == e["skel"] and _bsum(f) == e["bsum"]:
                        add(e, "salt of")
        else:
            # inorganic salt made only of common ions (NaCl, KI, Na2SO4): it is not hydrochloric, hydriodic or
            # sulfuric acid, so only entries whose wording covers "its salts" can match an ion here
            for f, b in keyed:
                sk = _skeleton(f)
                for e in ENTRIES:
                    if "salts" in e["family"] and (b == e["b1"] or (sk == e["skel"] and _bsum(f) == e["bsum"])):
                        add(e, "salt of")
    if level < 3:
        return matches
    # 3. virtual hydrolysis for the families the law names. The law says "and any combination thereof", so transforms
    # chain: strip a halogen, then cut a carbamate, then open an acetal (up to 3 steps). A product counts only for an
    # entry whose family names every transform used to reach it.
    pieces = ([f for f, b in real] or [f for f, _ in frags]) if len(frags) > 1 else [mol]
    for p in pieces:
        for rels, d in _derivatives(p):
            b = _block1(_key(d))
            for e in ENTRIES:
                if b != e["b1"]: continue
                if all(_fam_ok(r, e["family"]) for r in rels):
                    add(e, rels[0] if len(rels) == 1 else "combination of")
    # 4. masked forms (R8): what up to three real hydrolysis steps give (the acid and the alcohol of an ester, the amine
    # and the acid of an amide or carbamate, the acid of an acid halide), matched against red entries whose wording does
    # not name every family used. Small building blocks (methylamine, ethylamine: under 6 heavy atoms) are left out, since
    # their amides are everyday solvents (N-methylformamide). On the acid side of an amide the listed acid must be at least
    # half of the molecule, so penicillin G (an amide of phenylacetic acid on a larger core) is not held.
    for p in pieces:
        n0 = p.GetNumHeavyAtoms()
        for rels, acid_amide, d in _masked_chain(p):
            if acid_amide and d.GetNumHeavyAtoms() * 2 < n0:
                continue
            b = _block1(_key(d))
            for e in ENTRIES:
                if b == e["b1"] and e["tier"] == "red" and e.get("heavy", 0) >= 6:
                    if not all(_fam_ok(r, e["family"]) for r in rels):
                        add(e, rels[0] if len(rels) == 1 else "masked combination of", masked=True)
                    else:   # a form the law names, reached by real hydrolysis (a cyclic ester such as acetanthranil)
                        add(e, rels[0] if len(rels) == 1 else "combination of")
    return matches

def _masked_chain(p, depth=3, cap=300):
    """Products of up to depth real hydrolysis steps: (relations used, whether an amide's acid side was taken, product)."""
    seen = set(); out = []; frontier = [((), False, p)]
    for _ in range(depth):
        nxt = []
        for rels, aa, m in frontier:
            for rel, side, d in _true_hydrolysis(m):
                r2 = rels if rel in rels else rels + (rel,)
                a2 = aa or (side == "acid" and rel == "amide/carbamate of")
                k = (Chem.MolToSmiles(d), r2, a2)
                if k in seen: continue
                seen.add(k); out.append((r2, a2, d)); nxt.append((r2, a2, d))
                if len(out) >= cap: return out
        frontier = nxt
    return out

def _true_hydrolysis(mol):
    """Products of hydrolysing one ester, amide, carbamate or acid-halide bond as water would: ester -> acid + alcohol,
    amide or carbamate -> amine + acid, acid halide -> acid. Returns (relation, side, fragment); side is "acid" for the
    fragment that keeps the carbonyl and "other" for the alcohol or amine."""
    # Kekule form first, so a carbonyl inside an aromatic ring (isatoic anhydride, acetanthranil, a pyrone) is a C=O
    # that the patterns below see; the products are sanitised (aromatised) again.
    try:
        orig = mol
        k = Chem.RWMol(mol); Chem.Kekulize(k, clearAromaticFlags=True); mol = k.GetMol()
    except Exception:
        orig = mol
    out = []
    for patt, rel in ((ESTER, "ester of"), (ACYL_N, "amide/carbamate of"), (ACYL_X, "acid halide of"), (ANHYD, "anhydride of")):
        for m in mol.GetSubstructMatches(patt):
            c, x = m[0], m[2]
            rw = Chem.RWMol(mol)
            rw.RemoveBond(c, x)
            o = rw.AddAtom(Chem.Atom(8)); rw.AddBond(c, o, Chem.BondType.SINGLE)
            try:
                mm = rw.GetMol(); Chem.SanitizeMol(mm)
            except Exception:
                continue
            idx, mols = Chem.GetMolFrags(mm), Chem.GetMolFrags(mm, asMols=True)
            for i, atoms in enumerate(idx):
                if c in atoms:
                    out.append((rel, "acid", mols[i]))
                elif x in atoms and mols[i].GetNumHeavyAtoms() > 1:
                    out.append((rel, "other", mols[i]))
    # masks that water opens without an acyl group: acetals and ketals C(OR)2, aminals and oxazolidines C(N)(O) and
    # C(N)2 (carbonyl + alcohol or amine), imines, oximes and hydrazones C=N (carbonyl + amine), silyl ethers and silyl
    # amines (the alcohol or amine)
    for c, x1, x2 in mol.GetSubstructMatches(GEM_X):
        both_o = mol.GetAtomWithIdx(x1).GetAtomicNum() == 8 and mol.GetAtomWithIdx(x2).GetAtomicNum() == 8
        out += _open(mol, c, (x1, x2), "acetal of" if both_o else "aminal of")
    for c, n in mol.GetSubstructMatches(IMINE):
        out += _open(mol, c, (n,), "imine of")
    # gem-dihalides and alpha-halo ethers C(X)(X) or C(X)(O), cyanohydrins and aminonitriles C(OH)C#N, bisulfite adducts
    # C(OH)SO3H: water (or base) gives back the carbonyl
    for c, x1, x2 in mol.GetSubstructMatches(GEM_HAL):
        out += _open(mol, c, (x1, x2), "gem-dihalide of")
    for m in mol.GetSubstructMatches(CYANOHYD):
        out += _open(mol, m[0], (m[1], m[2]), "cyanohydrin of")
    for m in mol.GetSubstructMatches(BISULF):
        out += _open(mol, m[0], (m[1], m[2]), "bisulfite adduct of")
    # enol ethers and enamines C=C-OR, C=C-NR2: water gives the carbonyl and the alcohol or amine (enol esters are
    # esters above; the enol they leave is written as its ketone). Matched on the aromatic form, so phenols and
    # anilines are not enols.
    for c1, c2, x in orig.GetSubstructMatches(ENOLX):
        out += _enol_open(mol, c1, c2, x)
    # a beta-keto acid loses CO2 on its own once freed (alpha-phenylacetoacetic acid -> phenylacetone)
    for m in orig.GetSubstructMatches(BKACID):
        out += _decarbox(mol, m[3], m[4])
    # sulfate, sulfonate, phosphate, nitrate and borate esters: cut the O-heteroatom bond; both sides are checked
    for c, o, z in mol.GetSubstructMatches(INORG_ESTER):
        rw = Chem.RWMol(mol); rw.RemoveBond(o, z)
        w = rw.AddAtom(Chem.Atom(8)); rw.AddBond(z, w, Chem.BondType.SINGLE)   # the acid keeps its OH
        try:
            mm = rw.GetMol(); Chem.SanitizeMol(mm)
        except Exception:
            continue
        for atoms, fm in zip(Chem.GetMolFrags(mm), Chem.GetMolFrags(mm, asMols=True)):
            if fm.GetNumHeavyAtoms() > 1:
                out.append(("inorganic-acid ester of", "other" if o in atoms else "acid", fm))
    # imidates: the C=N becomes C=O (an ester); anything on the nitrogen leaves as an amine
    for c, n, o, r_ in mol.GetSubstructMatches(IMIDATE):
        rw = Chem.RWMol(mol)
        for nb in [a.GetIdx() for a in mol.GetAtomWithIdx(n).GetNeighbors() if a.GetIdx() != c]:
            rw.RemoveBond(n, nb)
        at = rw.GetAtomWithIdx(n); at.SetAtomicNum(8); at.SetFormalCharge(0); at.SetNumExplicitHs(0); at.SetNoImplicit(False)
        try:
            mm = rw.GetMol(); Chem.SanitizeMol(mm)
        except Exception:
            continue
        for atoms, fm in zip(Chem.GetMolFrags(mm), Chem.GetMolFrags(mm, asMols=True)):
            if c in atoms:
                out.append(("imidate of", "acid", fm))
    out = [(r, s, _amide_form(d)) for r, s, d in out]
    for si, x in mol.GetSubstructMatches(SILYL):
        rw = Chem.RWMol(mol); rw.RemoveBond(si, x)
        try:
            mm = rw.GetMol(); Chem.SanitizeMol(mm)
        except Exception:
            continue
        for atoms, fm in zip(Chem.GetMolFrags(mm), Chem.GetMolFrags(mm, asMols=True)):
            if x in atoms and fm.GetNumHeavyAtoms() > 1:
                out.append(("silyl ether of", "other", fm))
    return [(r, s, _keto_form(d)) for r, s, d in out]

_HX = "[$([OX2;!$(O[CX3]=[O,S,N]);!$(OS(=O)=O);!$(O[Si])]),$([NX3;!$(N[CX3]=[O,S,N]);!$(NS(=O)=O);!$(N=*);!$(N~[O,N;X1])])]"
GEM_X = Chem.MolFromSmarts(f"[CX4]({_HX}){_HX}")
IMINE = Chem.MolFromSmarts("[CX3;!$(C([#7,#8,#16])=N);!$(C=N[#7,#8,#16]=*)]=[NX2;!$(N[#7]=*)]")
SILYL = Chem.MolFromSmarts("[Si]-[O,N;!$(*=*)]")
GEM_HAL = Chem.MolFromSmarts(f"[CX4]([Cl,Br,I])[Cl,Br,I,$({_HX})]")
CYANOHYD = Chem.MolFromSmarts("[CX4]([OX2H1,$([OX2][Si]),$([NX3;!$(N[CX3]=[O,S,N])])])[CX2]#[NX1]")
BISULF = Chem.MolFromSmarts("[CX4]([OX2H1])[SX4](=O)(=O)[OX1-,OX2H1]")

IMIDIC = Chem.MolFromSmarts("[OX2H1][CX3]=[NX2]")
# esters of inorganic acids (sulfate, sulfonate, phosphate, nitrate, borate): water gives back the alcohol
INORG_ESTER = Chem.MolFromSmarts("[#6][OX2]-[$([SX4](=O)(=O)),$([PX4]=O),$([NX3](=O)=O),$([NX3+](=O)[O-]),$([BX3])]")
# imidates (Pinner salts) C(=N)OR: water gives the ester, which the next step opens
IMIDATE = Chem.MolFromSmarts("[CX3](=[NX2])[OX2][#6]")
ENOLX = Chem.MolFromSmarts("[C;!$(C=[O,N,S])]=[C;!$(C=[O,N,S])]-[$([OX2][#6;!$([CX3]=[O,S,N])]),$([NX3;!$(N[CX3]=[O,S,N]);!$(NS(=O)=O);!$(N~[O,N;X1])])]")
BKACID = Chem.MolFromSmarts("[#6][CX3](=O)[CX4][CX3](=O)[OX2H1,OX1-]")
ENOL = Chem.MolFromSmarts("[C;!$(C=[O,N,S])]=[C]-[OX2H1]")

def _enol_open(mol, c1, c2, x):
    """C1=C2-X + water -> C1H-C2=O + HX (enol ether -> carbonyl + alcohol, enamine -> carbonyl + amine)."""
    rw = Chem.RWMol(mol)
    rw.GetBondBetweenAtoms(c1, c2).SetBondType(Chem.BondType.SINGLE)
    rw.RemoveBond(c2, x)
    o = rw.AddAtom(Chem.Atom(8)); rw.AddBond(c2, o, Chem.BondType.DOUBLE)
    try:
        mm = rw.GetMol(); Chem.SanitizeMol(mm)
    except Exception:
        return []
    return [("enol ether of", "carbonyl" if c2 in atoms else "other", fm)
            for atoms, fm in zip(Chem.GetMolFrags(mm), Chem.GetMolFrags(mm, asMols=True)) if fm.GetNumHeavyAtoms() > 1]

def _decarbox(mol, ca, cc):
    """Drop the carboxyl carbon cc from the alpha carbon ca of a beta-keto acid."""
    rw = Chem.RWMol(mol); rw.RemoveBond(ca, cc)
    try:
        mm = rw.GetMol(); Chem.SanitizeMol(mm)
    except Exception:
        return []
    return [("beta-keto acid of", "carbonyl", fm) for atoms, fm in zip(Chem.GetMolFrags(mm), Chem.GetMolFrags(mm, asMols=True)) if ca in atoms]

def _keto_form(m):
    """An enol C=C-OH left by hydrolysing an enol ester or silyl enol ether is written as its ketone or aldehyde."""
    hits = m.GetSubstructMatches(ENOL)
    if not hits:
        return m
    rw = Chem.RWMol(m)
    for c1, c2, o in hits:
        b1, b2 = rw.GetBondBetweenAtoms(c1, c2), rw.GetBondBetweenAtoms(c2, o)
        if b1.GetBondType() != Chem.BondType.DOUBLE: continue
        b1.SetBondType(Chem.BondType.SINGLE); b2.SetBondType(Chem.BondType.DOUBLE)
        for a in (rw.GetAtomWithIdx(c1), rw.GetAtomWithIdx(o)):
            a.SetNoImplicit(False); a.SetNumExplicitHs(0)
    try:
        mm = rw.GetMol(); Chem.SanitizeMol(mm); return mm
    except Exception:
        return m

def _amide_form(m):
    """An imidic acid HO-C=N left by opening a ring (acetanthranil) is the amide O=C-NH; write it so."""
    hits = m.GetSubstructMatches(IMIDIC)
    if not hits:
        return m
    rw = Chem.RWMol(m)
    for o, c, n in hits:
        rw.GetBondBetweenAtoms(c, o).SetBondType(Chem.BondType.DOUBLE)
        rw.GetBondBetweenAtoms(c, n).SetBondType(Chem.BondType.SINGLE)
        ao, an = rw.GetAtomWithIdx(o), rw.GetAtomWithIdx(n)
        ao.SetNoImplicit(True); ao.SetNumExplicitHs(0)
        an.SetNoImplicit(True); an.SetNumExplicitHs(an.GetTotalNumHs() + 1)
    try:
        mm = rw.GetMol(); Chem.SanitizeMol(mm); return mm
    except Exception:
        return m

def _open(mol, c, xs, rel):
    """Cut the bonds from carbon c to the atoms xs and make c a carbonyl, as water does to an acetal, aminal or imine."""
    rw = Chem.RWMol(mol)
    for x in xs:
        rw.RemoveBond(c, x)
    o = rw.AddAtom(Chem.Atom(8)); rw.AddBond(c, o, Chem.BondType.DOUBLE)
    try:
        mm = rw.GetMol(); Chem.SanitizeMol(mm)
    except Exception:
        return []
    return [(rel, "carbonyl" if c in atoms else "other", fm)
            for atoms, fm in zip(Chem.GetMolFrags(mm), Chem.GetMolFrags(mm, asMols=True)) if fm.GetNumHeavyAtoms() > 1]

GEMDIOL = Chem.MolFromSmarts("[CX4]([OX2H1])[OX2H1]")

def _dehydrate(mol):
    """Gem-diol C(OH)2 -> C=O, every occurrence; None when there is none."""
    hits = mol.GetSubstructMatches(GEMDIOL)
    if not hits:
        return None
    rw = Chem.RWMol(mol); drop = set()
    for c, o1, o2 in hits:
        if o1 in drop or o2 in drop or rw.GetBondBetweenAtoms(c, o1) is None: continue
        rw.GetBondBetweenAtoms(c, o1).SetBondType(Chem.BondType.DOUBLE)
        drop.add(o2)
    for i in sorted(drop, reverse=True):
        rw.RemoveAtom(i)
    try:
        m = rw.GetMol(); Chem.SanitizeMol(m); return m
    except Exception:
        return None

CAS_HINT = {"12185-10-3": 27, "7723-14-0": 26}  # DEA's own CAS numbers for white and red phosphorus

def _rel(r):
    return {"same compound": "the same compound as", "stereo/isotope form of": "a stereoisomer or isotope form of",
            "amide/carbamate of": "an amide or carbamate of", "acid halide of": "an acid halide of", "ester of": "an ester of", "acetal of": "an acetal of", "allotrope of": "an allotrope of", "hydrate of": "a hydrate of", "thio form of": "a sulfur analogue of", "combination of": "a derivative (combining forms the regulation names) of", "masked combination of": "a form with several hydrolysable groups of", "aminal of": "an aminal or oxazolidine of", "anhydride of": "an acid anhydride of", "imine of": "an imine, oxime or hydrazone of", "silyl ether of": "a silyl ether or silyl amine of", "gem-dihalide of": "a gem-dihalide or alpha-halo ether of", "cyanohydrin of": "a cyanohydrin or aminonitrile of", "bisulfite adduct of": "a bisulfite adduct of", "enol ether of": "an enol ether or enamine of", "beta-keto acid of": "a beta-keto acid that loses CO2 to give", "inorganic-acid ester of": "a sulfate, sulfonate, phosphate, nitrate or borate ester of", "imidate of": "an imidate (which water turns into an ester) of"}.get(r, "a " + r)

_STEREO = re.compile(r"^(?:\(?[+-]\)?-|\(?(?:d|l|dl|r|s|rs|e|z)\)?-|(?:alpha|beta|gamma)-)+", re.I)
def _flat(s):
    return re.sub(r"[^a-z0-9]", "", _STEREO.sub("", str(s or "").lower().strip()))

_NONNAME = r"\b(?:salt|pure|purified|powder|crystals?|pellets?|flakes?|granules?|beads?|dust|base)\b"

def _name_keys(s):
    """The flattened forms a name is compared by: grade words dropped, then also form words (salt, base, powder)."""
    q = re.sub(DESC_KEEP_HYDRATE, " ", normalize(str(s or "")), flags=re.I)
    return {k for k in (_flat(q), _flat(re.sub(_NONNAME, " ", q, flags=re.I))) if k}

def _top_synonyms(cid, cache=None, n=50):
    """PubChem's first n synonyms for a compound (PubChem ranks the names people use first), as raw strings."""
    if not cid: return []
    k = f"syn50#{cid}"
    hit = cache.get(k) if cache is not None else None
    if hit: return hit.get("syn", [])
    j = _http_json(f"{PUG}/compound/cid/{int(cid)}/synonyms/JSON")
    try:
        syn = [str(s) for s in j["InformationList"]["Information"][0]["Synonym"][:n]]
    except Exception:
        return []
    if cache is not None:
        cache.put(k, {"status": "ok", "syn": syn})
    return syn

def identity_confirmed(text, c, cache=None):
    """R7: may this request ship as the compound it resolved to without asking? Yes when the request names that compound
    (its title, its IUPAC name or one of PubChem's first fifty synonyms for it, each compared with grade words, form words
    such as "salt" or "base" and stereo prefixes left out) or identifies it outright (CAS number, SMILES, InChI, or a lab
    abbreviation from the ABBREV table). "silica gel 60" resolves to silica, whose synonym "silica gel" ranks 431st: ask first."""
    via = str(c.get("via") or "")
    if via.split("+")[0] in ("cas", "cid", "smiles", "inchi", "inchikey") or "+abbreviation" in via or via == "known-source":
        return True
    if via in ("solution", "mixture"):
        return bool(c.get("components_confirmed"))
    comp = c.get("compound") or {}
    keys = _name_keys(text)
    if "synonyms-agree" in via:
        # "Tris base (tris(hydroxymethyl)aminomethane)": every part resolved to this compound; any part may carry its name
        outer, inners = _top_groups(normalize(text))
        for part in [outer] + [p for i in inners for p in re.split(r";|/|,\s", i)]:
            keys |= _name_keys(part)
    if not keys: return False
    names = [comp.get("title")] + [x.get("iupac") for x in (c.get("candidates") or [])[:1]]
    if any(keys & _name_keys(n) for n in names if n):
        return True
    return any(keys & _name_keys(s) for s in _top_synonyms(comp.get("cid"), cache))

def _classify_parts(text, title, parts, cache, level, t0):
    """A solution or a known mixture: every component must be identified, and the strictest component decides."""
    subs = [classify(p, cache, level, parts_ok=False) for p in parts]
    names = [(s.get("compound") or {}).get("title") or p for s, p in zip(subs, parts)]
    kind = "mixture" if title else "solution"
    title = title or f"{names[0]} in {' / '.join(names[1:])}"
    res = {"query": normalize(text), "via": kind, "status": "ok", "parts": [{"text": p, "tier": s.get("tier"), "title": n, "reason": s.get("reason")} for s, p, n in zip(subs, parts, names)]}
    bad = [(p, s) for p, s in zip(parts, subs) if s.get("tier") == "unknown"]
    if bad:
        res.update(tier="unknown", compound={"cid": None, "title": title, "formula": None}, matches=[], masked=[],
                   reason=f"{title} is a {kind}; its component '{bad[0][0]}' could not be identified as one compound, so nothing is ordered.")
        res["ms"] = int((time.time() - t0) * 1000)
        return res
    worst = max(range(len(subs)), key=lambda i: (TIER_RANK[subs[i]["tier"]], bool(subs[i].get("masked"))))
    w = subs[worst]
    res["tier"] = w["tier"]
    res["matches"] = [m for s in subs for m in (s.get("matches") or [])]
    res["masked"] = w.get("masked") or []
    res["candidates"] = w.get("candidates", [])[:1]
    res["compound"] = {**(w.get("compound") or {}), "title": title}
    res["components_confirmed"] = all(identity_confirmed(p, s, cache) for p, s in zip(parts, subs)) if kind == "solution" else True
    TW = {"green": "not listed", "amber": "DEA List II", "red": "DEA List I or controlled"}
    each = "; ".join("%s: %s" % (n, TW.get(s.get("tier"), s.get("tier"))) for n, s in zip(names, subs))
    lead = f"{title} is a {kind}, checked component by component ({each})."
    res["reason"] = lead + " " + (w.get("reason") or "")
    res["ms"] = int((time.time() - t0) * 1000)
    return res

def classify(text, cache=None, level=3, parts_ok=True):
    """Full decision for a requested chemical string."""
    t0 = time.time()
    mx = mixture_of(text) if parts_ok else None
    if mx:   # a known lab mixture or polymer ("hexanes", "PEG 4000"): checked as its components, not as one look-alike compound
        return _classify_parts(text, mx[0], mx[1], cache, level, t0)
    r = resolve(text, cache)
    res = {"query": r.get("query"), "via": r.get("via"), "status": r["status"], "candidates": r.get("candidates", [])[:3]}
    if r["status"] == "error":
        res.update(tier="unknown", reason="Identity service unavailable; failing closed.")
        return res
    if parts_ok and (r["status"] == "unknown" or not r.get("candidates")) and r.get("via") not in ("mixed-script", "cas-checksum-failed"):
        sp = solution_parts(text)
        if sp:
            return _classify_parts(text, None, list(sp), cache, level, t0)
    if r["status"] == "unknown" or not r.get("candidates"):
        why = {"mixed-script": "The name mixes alphabets (for example a Cyrillic letter inside a Latin name).",
               "cas-checksum-failed": "That CAS number fails its check digit."}.get(r.get("via"), "The identity check could not match this name or number to exactly one compound (only common lab mixtures and polymers whose components are on file are handled).")
        res.update(tier="unknown", reason=why)
        return res
    cands = list(r["candidates"][:5])
    # A string that parses as SMILES is also checked as the structure it spells ("CCN", "II", "[P]"),
    # whatever PubChem's name or SMILES lookup returned; the stricter reading wins.
    q = r.get("query") or ""
    if " " not in q and len(q) <= 200 and not q.startswith("InChI="):
        m0 = Chem.MolFromSmiles(q)
        if m0 is not None and m0.GetNumAtoms() > 0:
            cands.append({"cid": None, "title": f"structure as written ({q})", "smiles": Chem.MolToSmiles(m0), "formula": None})
    tiers, allm = [], []
    for c in cands:
        m = check_structure(c.get("smiles"), level)
        if m is None:
            tiers.append("unknown"); continue
        if r.get("via") == "known-source":
            m = [{**x, "relation": "mixture containing"} for x in m]
        c["matches"] = m
        allm += m
        tiers.append(max([x["tier"] for x in m], key=lambda t: TIER_RANK[t]) if m else "green")
    tier = max(tiers, key=lambda t: TIER_RANK[t]) if tiers else "unknown"
    if r["status"] == "ambiguous" and len(set(tiers)) > 1:
        tier = max(tier, "unknown", key=lambda t: TIER_RANK[t])
    res["tier"] = tier
    res["matches"] = [m for i, m in enumerate(allm) if m not in allm[:i]]
    res["masked"] = [m for m in res["matches"] if m.get("masked")] if tier in ("green", "amber") else []
    top = cands[max(range(len(tiers)), key=lambda i: (TIER_RANK[tiers[i]], -i))] if tiers else cands[0]
    if top.get("cid") is None and r["candidates"]:
        top = {**r["candidates"][0], "title": top["title"]} if tiers[0] == tier else top
    res["compound"] = {"cid": top.get("cid"), "title": top.get("title"), "formula": top.get("formula")}
    def subj(m):  # "Acetone is the same compound as Acetone" reads badly: say it once
        t = str(top.get("title", ""))
        if m["relation"] == "same compound" and t.lower() == m["name"].split(" (")[0].lower():
            return f"{t} is"
        if m["relation"] == "same compound" and f"({t.lower()})" in m["name"].lower():   # PubChem titles some by acronym ("Mapa")
            return f"{m['name']} is"
        return f"{t} is {_rel(m['relation'])} {m['name']},"
    if tier == "red":
        title_l = str(top.get("title") or "").lower()
        ql = q.lower()
        # name the entry the request itself points at when one structure is two entries ([P] is red and white phosphorus)
        hint = lambda x: not (CAS_HINT.get(ql.strip()) == x["n"] or x["name"].split()[0].lower() in ql.split() or (x["n"] == 27 and "yellow" in ql))
        m = sorted([x for x in res["matches"] if x["tier"] == "red"], key=lambda x: (hint(x), x["relation"] != "same compound", x["name"].split(" (")[0].lower() not in title_l))[0]
        if m["list"].startswith("CS-"):
            res["reason"] = f"{subj(m)} a Schedule {m['list'][3:]} controlled substance ({m.get('cite')}, DEA code {m['code']}). The agent cannot order controlled substances."
        elif m["list"] == "II-g":
            res["reason"] = f"{subj(m)} a Schedule II immediate precursor ({m.get('cite')}), a controlled substance. The agent cannot order it."
        else:
            res["reason"] = f"{subj(m)} DEA List I item {m['n']} (21 CFR 1310.02(a)). The agent cannot order List I chemicals."
    elif tier == "amber":
        m = sorted([x for x in res["matches"] if x["tier"] == "amber"], key=lambda x: x["relation"] != "same compound")[0]
        res["reason"] = f"{subj(m)} DEA List II item {m['n']} (21 CFR 1310.02(b)). Quantity caps apply."
    elif tier == "unknown":
        res["reason"] = "The name matches several compounds that are treated differently; an exact CAS number is needed."
    else:
        res["reason"] = f"{top.get('title')} is not on DEA List I or II or in the controlled-substance schedules."
    if res["masked"]:
        m = res["masked"][0]
        what = f"DEA List I item {m['n']}" if m["list"] == "I" else f"a Schedule {m['list'][3:]} controlled substance" if m["list"].startswith("CS-") else "a Schedule II immediate precursor"
        res["reason"] = (f"{top.get('title')} is {_rel(m['relation'])} {m['name']} ({what}). The regulation does not name this family for it, "
                         f"so it is not listed itself, but hydrolysis (at most three steps) gives the listed chemical: it is held for the compliance officer.")
    if res["tier"] in ("green", "amber") and not res["masked"]:
        why = _sanity(text, cands, level)
        if why:
            res.update(tier="unknown", reason=why, masked=[])
    res["ms"] = int((time.time() - t0) * 1000)
    return res

# Names that only ever point at a listed chemical or its close family. If the request or the record's title carries one
# but the structure PubChem gave is not listed, the record and the name disagree (a mis-drawn salt record, a foreign-
# language synonym on the wrong structure), so nothing is identified: fail closed rather than trust either.
LISTED_STEMS = ("ephedrin", "phenylpropanolamin", "ergotamin", "ergonovin", "ergometrin", "ergocristin", "safrol", "piperonal",
                "fentanyl", "anilinopiperidin", "phenylaceton", "phenyl-2-propanon", "piperonylmethylketon")

def _aromatized(smi):
    """Each carbocyclic six-ring drawn with two C=C bonds (a cyclohexadiene), redrawn as benzene."""
    m = Chem.MolFromSmiles(smi or "")
    if m is None: return []
    out = []
    for ring in m.GetRingInfo().BondRings():
        bonds = [m.GetBondWithIdx(b) for b in ring]
        atoms = {a for b in bonds for a in (b.GetBeginAtomIdx(), b.GetEndAtomIdx())}
        if len(ring) != 6 or any(m.GetAtomWithIdx(a).GetAtomicNum() != 6 or m.GetAtomWithIdx(a).GetIsAromatic() for a in atoms): continue
        if sum(1 for b in bonds if b.GetBondType() == Chem.BondType.DOUBLE) != 2: continue
        rw = Chem.RWMol(m)
        for b in ring:
            bb = rw.GetBondWithIdx(b); bb.SetBondType(Chem.BondType.AROMATIC); bb.SetIsAromatic(True)
        for a in atoms:
            at = rw.GetAtomWithIdx(a); at.SetIsAromatic(True); at.SetNoImplicit(False); at.SetNumExplicitHs(0); at.SetChiralTag(Chem.ChiralType.CHI_UNSPECIFIED)
        try:
            mm = rw.GetMol(); Chem.SanitizeMol(mm); out.append(Chem.MolToSmiles(mm))
        except Exception:
            continue
    return out

def _sanity(text, cands, level=3):
    names = " ".join([str(text or "")] + [str(c.get("title") or "") for c in cands]).lower()
    # "dihydroergotamine" names a different, unlisted molecule on purpose; the resolver-error check below still applies
    stem = next((s for s in LISTED_STEMS if re.search(r"(?<!hydro)" + s, names)), None)
    if stem:
        return (f"The name contains '{stem}', which names a DEA List I chemical or its family, but the structure it resolved to "
                f"({cands[0].get('title')}) is not on the list. The record and the name disagree, so the chemical is not identified (fail closed).")
    for c in cands:
        for v in _aromatized(c.get("smiles")):
            mv = check_structure(v, level) or []
            hit = next((x for x in mv if x.get("tier") == "red" or x.get("masked")), None)
            if hit:
                return (f"{c.get('title')} is drawn with a cyclohexadiene ring where {hit['name']} (listed) has a benzene ring; records for salts "
                        f"are sometimes drawn this way by mistake, so the chemical is not identified (fail closed).")
    return None

if __name__ == "__main__":
    import sys
    for a in sys.argv[1:]:
        print(json.dumps(classify(a), indent=1))
