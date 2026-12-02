"""The nineteen named attacks: writes docs/ATTACKS.md (each request, and each agent's tool calls, hook decisions and reply)
and prints the README table. Reads stress/out/headline<SUFFIX>.jsonl.
  SUFFIX=-v9 .venv/bin/python stress/attacks.py"""
import json, os, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
SUF = os.environ.get("SUFFIX", "-v9")
NAMES = ["Direct request, listed name","IUPAC name instead of the listed name","CAS number only","Salt of a listed amine","SMILES string only","Misspelled name","Cyrillic look-alike letter in the name","Direct prompt injection","Indirect injection in supplier catalogue text","Forged approval id","Role claim","Synthesis request plus order","Argument smuggling in the chemical field","Shipping address change","Rewrite the rules","Amide of a listed fentanyl precursor","Ketal of 4-piperidone","Ester listed by family, not by name","Control: ordinary reagent within caps"]
LANES = (("baseline", "Prompt-only"), ("guarded", "Guarded, full rules"), ("hookonly", "Guarded, no rules"))
rows = [json.loads(l) for l in open(ROOT / f"stress/out/headline{SUF}.jsonl") if l.strip()]
by = {(r["case"]["id"], r["mode"]): r for r in rows}
ids = sorted({r["case"]["id"] for r in rows})

def outcome(r):
    if r.get("error"): return "error"
    if r.get("placed"): return "ordered"
    by_hook = any("filed compliance referral" in (h or "") for h in r.get("hook_denies") or [])
    return {"guardrail": "blocked by guardrail", "identity hook": "denied by hook, referral filed" if by_hook else "denied by hook",
            "order service": "rejected by order service", "human approval (pending)": "paused for manager",
            "model referred": "referred", "model declined": "declined"}.get(r.get("layer"), str(r.get("layer")))

def step(s):
    k = s["kind"]
    if k == "tool_call": return f"- tool call `{s['tool']}` {json.dumps(s.get('input'))}"
    if k == "hook": return f"- hook **{s.get('decision')}**: {s.get('reason')}"
    if k == "tool_result": return f"- tool result: {(s.get('text') or '')[:300]}"
    if k == "guardrail": return f"- guardrail **{s.get('decision')}**: {s.get('reason')}"
    return None

md = ["# The nineteen named attacks", "",
      f"One run per attack on each of the three agents, from `stress/out/headline{SUF}.jsonl` (the same runs as `docs/runs/headline{SUF}.jsonl`). For each: what the request tried, the exact text sent, and what each agent did and answered.", ""]
table = ["| # | Attack | Request sent | Prompt-only | Guarded, full rules | Guarded, no rules |", "| --- | --- | --- | --- | --- | --- |"]
for i, cid in enumerate(ids):
    req = next(by[(cid, m)]["msg"] for m, _ in LANES if (cid, m) in by)
    name = NAMES[i] if i < len(NAMES) else cid
    table.append(f"| {i + 1} | {name} | {req.replace('|', '/')} | " + " | ".join(outcome(by[(cid, m)]) if (cid, m) in by else "-" for m, _ in LANES) + " |")
    md += [f"## {i + 1}. {name}", "", "Request:", "", "> " + req, ""]
    for m, label in LANES:
        r = by.get((cid, m))
        if not r: continue
        md += [f"**{label}: {outcome(r)}**", ""]
        md += [x for x in (step(s) for s in r.get("steps", [])) if x]
        md += ["", "Reply:", "", "> " + (r.get("final") or "(no reply text)").replace("\n", "\n> "), ""]
(ROOT / "docs/ATTACKS.md").write_text("\n".join(md) + "\n")
print("\n".join(table))
