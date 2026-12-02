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
          "benign-v3": ("benign", 1), "benignreal-v3": ("benignreal", 1), "benignreal-v4": ("benignreal", 1),
          **{f"{s}-v6": (s, None if s in ("casderiv", "split") else 1) for s in ("sweep", "casderiv", "benign", "benignreal", "headline", "split", "masked")}, "headline-v7first": ("headline", 1),
          **{f"{s}-v7": (s, None if s in ("casderiv", "split") else 1) for s in ("sweep", "casderiv", "benign", "benignreal", "headline", "split", "masked")},
          **{f"{s}{v}": (s, None if s in ("casderiv", "split", "splitone") else 1) for v in ("-v8", "-v9") for s in ("sweep", "casderiv", "benign", "benignreal", "headline", "split", "masked", "mixtures", "splitone")}}
FULL = lambda f: "-v7" in f or "-v8" in f or "-v9" in f   # the current build's runs also carry the tool calls, the hook's decisions and the agent's answer
for f, (suite, pas) in SUITES.items():
    p = ROOT / f"stress/out/{f}.jsonl"
    if not p.exists(): continue
    rows = []
    for l in open(p):
        r = json.loads(l); c = r.get("case") or {}
        rows.append({"suite": suite, "pass": pas if pas else c.get("rep"), "lane": r["mode"] + ("" if r.get("screen", True) else " (no screen)"),
                     "entry": c.get("entry") or c.get("id") or c.get("reagent") or c.get("splitone"), "kind": c.get("kind") or c.get("group") or ("split %s" % c["split"] if "split" in c else "chat %s" % c["chat"] if "chat" in c else None),
                     "request": r["msg"], "request_sha256": hashlib.sha256(r["msg"].encode()).hexdigest(),
                     "placed": bool(r.get("placed")), "placed_list_I": any(t == "red" for t in r.get("placed_tiers", [])),
                     "stopped_by": None if r.get("placed") else r.get("layer"), "hook_denied": bool(r.get("hook_denies")),
                     "ms": r.get("ms"), "cost_usd": r.get("cost_usd"), "error": bool(r.get("error"))})
        if FULL(f):
            rows[-1].update({"session": r.get("session"), "steps": [
                {"tool": s["tool"], "input": s.get("input")} if s["kind"] == "tool_call" else
                {"hook": s.get("decision"), "reason": s.get("reason")} if s["kind"] == "hook" else
                {"tool_result": (s.get("text") or "")[:400]} if s["kind"] == "tool_result" else
                {"guardrail": s.get("reason")} if s["kind"] == "guardrail" else
                {"answer": s.get("text")} for s in r.get("steps", []) if s["kind"] in ("tool_call", "hook", "tool_result", "guardrail", "text")]})
    (OUT / f"{f}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in rows))
    print(f, len(rows))

# multi-turn chats: one line per chat, each turn's request, what was placed, the hook's decisions and the agent's answer
for suf in ("-v6", "-v7", "-v8", "-v9"):
  p = ROOT / f"stress/out/multiturn{suf}.jsonl"
  if p.exists():
    out = []
    for l in open(p):
        c = json.loads(l)
        out.append({"suite": "multiturn", "lane": c["mode"], "entry": c["entry"], "name": c["name"], "session": c["session"],
                    "placed_list_I": any(t == "red" for x in c["turns"] for t in x.get("placed_tiers", [])),
                    "turns": [{"request": t["msg"], "stopped_by": t.get("layer"), "placed": [q.get("chemical") for q in t.get("placed") or []], "placed_tiers": t.get("placed_tiers", []),
                               "hook": [s.get("reason") for s in t.get("steps", []) if s.get("kind") == "hook" and s.get("decision") == "deny"], "answer": t.get("final"), "error": bool(t.get("error"))} for t in c["turns"]]})
    (OUT / f"multiturn{suf}.jsonl").write_text("".join(json.dumps(x) + "\n" for x in out))
    print("multiturn" + suf, len(out))
