"""Resolve every substance in the controlled-substance schedules (21 CFR 1308.11-1308.15, eCFR XML in this folder)
to a PubChem compound. Rows are the regulation's tables: "(n) Name (systematic name; also known as ...)  DEA code".
Classes with no single structure (marihuana, "tetrahydrocannabinols", extracts) do not resolve and are listed as unresolved.
Run: python data/build_schedules.py  -> data/schedules.json
"""
import html, json, re, sys, time, urllib.parse, urllib.request, pathlib, concurrent.futures as cf
HERE = pathlib.Path(__file__).parent
BASE = "https://pubchem.ncbi.nlm.nih.gov/rest/pug"
SCHED = {"1308.11": "I", "1308.12": "II", "1308.13": "III", "1308.14": "IV", "1308.15": "V"}

def get(url):
    for i in range(5):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "precursor-gate/1.0"}), timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (400, 404): return None
            time.sleep(1.5 * (i + 1))
        except Exception:
            time.sleep(1.5 * (i + 1))
    return None

def resolve(name):
    j = get(f"{BASE}/compound/name/{urllib.parse.quote(name)}/cids/JSON")
    if not j: return None
    cid = j["IdentifierList"]["CID"][0]
    p = get(f"{BASE}/compound/cid/{cid}/property/Title,MolecularFormula,SMILES,InChIKey/JSON")
    if not p: return None
    return {"cid": cid, "n_cids": len(j["IdentifierList"]["CID"]), **p["PropertyTable"]["Properties"][0]}

def rows(sec):
    x = (HERE / f"ecfr-21cfr{sec}.xml").read_text()
    for tr in re.findall(r"<TR>(.*?)</TR>", x, re.S):
        tds = re.findall(r"<TD[^>]*>(.*?)</TD>", tr, re.S)
        if len(tds) < 2: continue
        text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", tds[0]))).strip()
        code = re.sub(r"\D", "", re.sub(r"<[^>]+>", "", tds[-1]))
        m = re.match(r"^\((\d+|[ivxl]+)\)\s*(.+)$", text)
        if not m or len(code) != 4: continue
        yield {"item": m.group(1), "text": m.group(2), "code": code}
    if sec == "1308.13":   # (f) anabolic steroids are a numbered paragraph list, all under DEA code 4000
        f = x[x.find("Anabolic steroids"):]
        f = f[:f.find("Hallucinogenic substances")]
        for p in re.findall(r"<P>(.*?)</P>", f, re.S):
            t = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", p))).strip()
            m = re.match(r"^\((\d+)\)\s*(.+?);?(?: and)?\.?$", t)
            if m: yield {"item": m.group(1), "text": m.group(2).rstrip(";"), "code": "4000"}

def trailing_group(text):
    """The balanced bracket group that ends the row, if a space precedes it: "(2C-T-2)" in "2-[4-(...)]ethanamine (2C-T-2)"."""
    t = text.rstrip(" .;,")
    if not t or t[-1] not in ")]": return None
    depth = 0
    for i in range(len(t) - 1, -1, -1):
        depth += t[i] in ")]"
        depth -= t[i] in "(["
        if depth == 0:
            return t[i + 1:-1] if i > 0 and t[i - 1] == " " else None
    return None

def names(text):
    # "(Other name: Brorphine)" can follow the "its isomers, esters, ... salts" clause: keep it before cutting the clause
    tail = trailing_group(text)
    named = tail if tail and re.match(r"(?:other names?|also known as|commonly known as)", tail, re.I) else None
    text = re.sub(r"(?:,| and)? (?:including )?(?:its|their) (?:respective )?(?:salts|isomers).*$", "", text).strip()
    text = re.sub(r"\s*Some (?:trade or )?other names?:?.*$", "", text).strip()
    main = re.split(r"\s[\(\[]", text, maxsplit=1)[0].strip(" ;,")
    alts = []
    par = trailing_group(text) or named
    if par:
        for a in re.split(r";\s*(?:also known as|other names?:?)?\s*", par, flags=re.I):
            a = re.sub(r"^(?:also known as|other names?:?|commonly known as)\s*", "", a, flags=re.I).strip(" ,;")
            if a: alts.append(a)
            # "(FUB-AMB, MMB-FUBINACA, AMB-FUBINACA)": a comma list of short code names
            if ", " in a and not re.search(r"\d,\d", a): alts += [s.strip() for s in a.split(", ") if s.strip()]
    alts = [a for a in alts if len(a) > 2]          # "also known as K" names nothing PubChem can pin down
    # a bare acronym ("SPA") is ambiguous on PubChem: try the systematic names first
    return alts + [main] if len(main) <= 5 and alts else [main] + alts

GREEK = {"α": "alpha", "β": "beta", "Δ": "delta-", "′": "'", "“": "", "”": ""}
def variants(n):
    v = [n]
    g = n
    for a, b in GREEK.items(): g = g.replace(a, b)
    v.append(g)
    v.append(re.sub(r"-\s*amine$", "amine", re.sub(r"(\w)-amine", r"\1amine", g)))
    v.append(re.sub(r"(\w) (amphetamine|fentanyl)", r"\1\2", g))
    out = []
    for x in v:
        if x and x not in out: out.append(x)
    return out

def display(text, used, res):
    nm = re.split(r"\s[\(\[]", text, maxsplit=1)[0].strip(" ;,")
    nm = re.sub(r"(?:,| and)? (?:its|their) (?:respective )?(?:salts|isomers).*$", "", nm).strip(" ,")
    # a row cut at its first bracket can leave a lone substituent ("Methyl"): name it by what resolved
    if len(nm) < 7 and res and (used or "").lower() != nm.lower(): nm = res.get("Title") or used
    return nm

def one(job):
    sec, r = job
    res, used = None, None
    for n in [v for n in names(r["text"])[:4] for v in variants(n)][:10]:
        res = resolve(n)
        # a name cut at its first bracket can resolve to a fragment ("Methyl"): skip anything under 4 heavy atoms
        if res and len(re.findall(r"[A-Z][a-z]?", re.sub(r"\[H\]|H\d*", "", res.get("SMILES") or ""))) >= 4: used = n; break
        res = None
    return {"list": "CS-" + SCHED[sec], "tier": "red", "n": r["code"], "name": display(r["text"], used, res), "code": r["code"], "item": r["item"],
            "family": ["salts", "optical_isomers"], "cite": f"21 CFR {sec}", "text": r["text"], "lookup": used, "pubchem": res}

# substances named inside running text rather than the tables
EXTRA = [("1308.12", {"item": "b4", "text": "Cocaine", "code": "9041"}), ("1308.12", {"item": "b4", "text": "Ecgonine", "code": "9180"}),
         ("1308.13", {"item": "d", "text": "Nalorphine", "code": "9400"}),
         ("1308.13", {"item": "c", "text": "Tiletamine", "code": "7295"}), ("1308.13", {"item": "c", "text": "Zolazepam", "code": "7295"})]
# optical isomers the schedules do not control: dextromethorphan (racemethorphan and levomethorphan are Schedule II) and
# dextrorphan (excluded by name in 1308.12(b)(1))
EXCLUDE = ["dextromethorphan", "dextrorphan"]
jobs = [(s, r) for s in SCHED for r in rows(s)] + EXTRA
print(len(jobs), "rows", file=sys.stderr)
with cf.ThreadPoolExecutor(3) as ex:
    out = list(ex.map(one, jobs))
seen, entries, unresolved = set(), [], []
for e in out:
    if not e["pubchem"] or not e["pubchem"].get("SMILES"): unresolved.append(e["text"]); continue
    k = (e["list"], e["pubchem"]["cid"])
    if k in seen: continue
    seen.add(k); entries.append(e)
exclude = [dict(name=n, **(resolve(n) or {})) for n in EXCLUDE]
(HERE / "schedules.json").write_text(json.dumps({"exclude": exclude, "source": "21 CFR 1308.11-1308.15 (eCFR, current as of 2026-11-27): https://www.ecfr.gov/current/title-21/chapter-II/subchapter-I/part-1308",
    "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "entries": entries, "unresolved": unresolved}, indent=1))
print(len(entries), "resolved,", len(unresolved), "unresolved", file=sys.stderr)
