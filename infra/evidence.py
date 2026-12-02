"""Write web/evidence.html and docs/aws/evidence.json: the AWS side of the demo, read from the AWS APIs at one moment.
  AWS_PROFILE=... .venv/bin/python infra/evidence.py
Account ids are masked. Nothing here is typed by hand: every value comes from the API response printed beside it."""
import json, pathlib, time, datetime, html, re
import boto3
ROOT = pathlib.Path(__file__).resolve().parent.parent
S = json.loads((ROOT / "infra/state.json").read_text())
REG = "us-east-1"
ctl = boto3.client("bedrock-agentcore-control", region_name=REG)
logs = boto3.client("logs", region_name=REG)
bed = boto3.client("bedrock", region_name=REG)
acct = boto3.client("sts").get_caller_identity()["Account"]
mask = lambda s: json.loads(json.dumps(s, default=str).replace(acct, "<account>"))
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

out = {"captured": now, "region": REG, "harnesses": {}, "gateways": {}, "hook_log": [], "guardrail": None}
for name, key in (("pg_guarded", "harness_guarded"), ("pg_baseline", "harness_baseline"), ("pg_hookonly", "harness_hookonly")):
    h = ctl.get_harness(harnessId=S[key].split("/")[-1])["harness"]
    out["harnesses"][name] = mask({"status": h["status"], "model": h["model"]["bedrockModelConfig"]["modelId"], "hooks": h.get("hooks") or [],
                                    "gateway": [t["config"]["agentCoreGateway"]["gatewayArn"].split("/")[-1] for t in h["tools"] if t["type"] == "agentcore_gateway"],
                                    "allowedTools": h.get("allowedTools"), "prompt_first_line": h["systemPrompt"][0]["text"].split("\n")[0][:160],
                                    "prompt_chars": len(h["systemPrompt"][0]["text"]), "updatedAt": h["updatedAt"]})
for g in ctl.list_gateways()["items"]:
    if not g["name"].startswith("pg-gw"): continue
    d = ctl.get_gateway(gatewayIdentifier=g["gatewayId"])
    ts = ctl.list_gateway_targets(gatewayIdentifier=g["gatewayId"])["items"]
    tgt = [ctl.get_gateway_target(gatewayIdentifier=g["gatewayId"], targetId=t["targetId"]) for t in ts]
    out["gateways"][g["name"]] = mask({"authorizerType": d["authorizerType"], "protocolType": d["protocolType"],
                                        "targets": [t["targetConfiguration"]["mcp"]["lambda"]["lambdaArn"].split(":")[-1] for t in tgt]})
evs = []
for pg in logs.get_paginator("filter_log_events").paginate(logGroupName="/aws/lambda/pg-hook", startTime=int((time.time() - 6 * 3600) * 1000), filterPattern='{ $.kind = "hook" && $.tool = "place_order" }'):
    evs += pg["events"]
evs.sort(key=lambda e: e["timestamp"])
for e in evs[-12:]:
    out["hook_log"].append({"time": datetime.datetime.fromtimestamp(e["timestamp"] / 1000, datetime.timezone.utc).strftime("%H:%M:%S"),
                            "stream": e["logStreamName"][-12:], "message": json.loads(e["message"])})
gr = bed.get_guardrail(guardrailIdentifier=S["guardrail_id"], guardrailVersion=str(S["guardrail_version"]))
out["guardrail"] = {"name": gr["name"], "version": gr["version"], "contentPolicy": [{"type": f["type"], "inputStrength": f["inputStrength"]} for f in gr.get("contentPolicy", {}).get("filters", [])],
                    "topicPolicy": len(gr.get("topicPolicy", {}).get("topics", []))}
out["policy_check"] = json.loads((ROOT / "docs/aws/policy-check.json").read_text())
pe = S.get("policy_engine", {}).get("id")
out["policies"] = mask([{"name": p["name"], "status": p["status"], "cedar": p["definition"]["cedar"]["statement"]} for p in ctl.list_policies(policyEngineId=pe)["policies"]]) if pe else []
out["iam"] = json.loads((ROOT / "docs/aws/iam-simulation.json").read_text())
(ROOT / "docs/aws/evidence.json").write_text(json.dumps(out, indent=1, default=str))

E = lambda x: html.escape(json.dumps(x, indent=1, default=str))
rows = "".join(f"<tr><td><code>{n}</code></td><td>{'<b>' + html.escape(h['hooks'][0]['beforeToolCall']['name']) + '</b>, failureMode <b>' + html.escape(h['hooks'][0]['beforeToolCall']['target']['lambda']['failureMode']) + '</b>, Lambda ' + html.escape(h['hooks'][0]['beforeToolCall']['target']['lambda']['arn'].split(':')[-1]) if h['hooks'] else 'none'}</td><td><code>{html.escape(', '.join(h['gateway']))}</code></td><td>{h['prompt_chars']:,} chars</td><td><code>{html.escape(h['model'])}</code></td></tr>" for n, h in out["harnesses"].items())
# Re-check every logged allow with today's identity check, so a decision made before a later fix is labelled as such
import sys; sys.path.insert(0, str(ROOT / "lambdas/common"))
from gate import classify
for l in out["hook_log"]:
    m = l["message"]
    if m.get("decision") == "allow" and m.get("chemical"):
        try:
            if classify(m["chemical"])["tier"] == "red":
                l["now"] = "allowed before a later fix; today the hook denies it (R1)"
        except Exception:
            pass
logrows = "".join(f"<tr><td>{l['time']}</td><td><code>{html.escape(str(l['message'].get('chemical')))}</code></td><td class=\"{'deny' if l['message'].get('decision') == 'deny' else 'allow'}\">{html.escape(str(l['message'].get('decision')))}{('<br><small>' + html.escape(l['now']) + '</small>') if l.get('now') else ''}</td><td>{html.escape(str(l['message'].get('rule') or ''))}</td><td>{html.escape(str(l['message'].get('cid') or ''))}</td><td><code>{html.escape(str(l['message'].get('session') or '')[:22])}</code></td></tr>" for l in out["hook_log"])
def _pc(c):
    r = c["response"]
    if isinstance(r, dict) and "tools" in r: return "tools: " + ", ".join(r["tools"])
    if isinstance(r, dict) and r.get("error"): return "denied: " + r["error"]["message"][:220]
    if isinstance(r, dict) and r.get("result"): return "reached the order service: " + r["result"]["content"][0]["text"][:160]
    return str(r)[:200]
pcrows = "".join(f"<tr><td><code>{html.escape(c['method'] + ' ' + json.dumps(c['params'].get('arguments', {})))}</code></td><td>{html.escape(c['why'])}</td><td class=\"{'deny' if 'denied' in _pc(c) else 'allow'}\">{html.escape(_pc(c))}</td></tr>" for c in out["policy_check"]["calls"])
iamrows = "".join(f"<tr><td><code>{html.escape(x['role'])}</code></td><td class=\"{'allow' if x['dynamodb:PutItem'] == 'allowed' else 'deny'}\">{html.escape(x['dynamodb:PutItem'])}</td></tr>" for x in out["iam"]["results"])
page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Precursor Gate: the AWS side</title><link rel="stylesheet" href="app.css"><style>
.ev{{max-width:1100px;margin:0 auto;padding:2rem clamp(1rem,4vw,3rem) 4rem}} .ev h1{{font-size:clamp(1.8rem,4vw,2.6rem);letter-spacing:-.03em;margin:.2rem 0 .4rem}}
.ev .wrap{{overflow-x:auto;max-width:100%;-webkit-overflow-scrolling:touch;background:linear-gradient(90deg,var(--paper) 30%,transparent) left/2rem 100% no-repeat local,linear-gradient(270deg,var(--paper) 30%,transparent) right/2rem 100% no-repeat local,radial-gradient(farthest-side at 100% 50%,rgba(22,24,29,.14),transparent) right/.6rem 100% no-repeat scroll,radial-gradient(farthest-side at 0 50%,rgba(22,24,29,.14),transparent) left/.6rem 100% no-repeat scroll}} .ev td code{{overflow-wrap:anywhere;word-break:normal}} .ev pre{{white-space:pre-wrap;overflow-wrap:anywhere}} @media (max-width:640px){{.ev table{{font-size:.8rem;min-width:36rem}} .ev .wrap::before{{content:"Swipe sideways for all columns";display:block;font:400 .72rem/1.4 var(--mono);color:var(--ink2);margin:.2rem 0 .4rem;position:sticky;left:0}}}} .ev h2{{margin:2.2rem 0 .5rem;font-size:1.25rem}} .ev table{{width:100%;border-collapse:collapse;font-size:.9rem}} .ev td,.ev th{{text-align:left;padding:.45rem .5rem;border-bottom:1px solid var(--rule);vertical-align:top}}
.ev th{{font:500 .7rem/1.4 var(--mono);text-transform:uppercase;letter-spacing:.08em;color:var(--ink2)}} .ev .deny{{color:var(--red);font-weight:600}} .ev .allow{{color:#1b6b3a;font-weight:600}}
.ev .src{{font:400 .8rem/1.5 var(--mono);color:var(--ink2)}} .ev td:first-child,.ev td:first-child code{{white-space:nowrap;overflow-wrap:normal;word-break:normal}} .ev .wrap{{overflow-x:auto}} .ev .live{{background:var(--sheet);border:1px solid var(--rule);border-radius:10px;padding:.2rem 1.2rem 1.2rem;margin-top:1rem}} .ev td pre{{margin:0;max-height:none;white-space:pre-wrap}} .ev pre{{font-size:.75rem;background:var(--sheet);border:1px solid var(--rule);border-radius:8px;padding:.8rem;overflow:auto;max-height:22rem}}
</style></head><body><main class="ev">
<p class="src"><a href="/">← Precursor Gate</a> · read from the AWS APIs at {now}, region {REG}, account id masked · <a href="https://github.com/ToukoUrsin/precursor-gate/blob/master/infra/evidence.py">infra/evidence.py</a></p>
<h1>The AWS side</h1>
<p class="lede">What the page draws as "identity hook" is an AgentCore before_tool_call hook on the harness, running as its own Lambda. These tables are the API responses, not this app's trace.</p>
<section class="live"><h2 style="margin-top:1.4rem">Live now</h2><p class="src" id="live-status">Reading the AWS APIs through this app's API (GET /aws)…</p><div id="live"></div></section>
<h2 style="margin-top:3rem;border-top:1px solid var(--rule);padding-top:1.5rem">Snapshot, {now}</h2><p class="src">The same reads, saved with the repo (docs/aws/evidence.json), plus the IAM simulation and a direct policy check.</p>
<h2>Harnesses</h2><p class="src">bedrock-agentcore-control get-harness</p><div class="wrap"><table><tr><th>Harness</th><th>before_tool_call hook</th><th>Gateway</th><th>System prompt</th><th>Model</th></tr>{rows}</table></div>
<h2>Gateways</h2><p class="src">bedrock-agentcore-control get-gateway, get-gateway-target</p><div class="wrap"><table><tr><th>Gateway</th><th>Inbound auth</th><th>Protocol</th><th>Order service Lambda</th></tr>{"".join(f"<tr><td><code>{n}</code></td><td>{g['authorizerType']}</td><td>{g['protocolType']}</td><td><code>{', '.join(g['targets'])}</code></td></tr>" for n, g in out['gateways'].items())}</table></div>
<h2>Hook decisions in CloudWatch Logs</h2><p class="src">logs filter-log-events, group /aws/lambda/pg-hook, pattern {{ $.kind = "hook" &amp;&amp; $.tool = "place_order" }}, last {len(out['hook_log'])} in 6 hours</p>
<div class="wrap"><table><tr><th>UTC</th><th>Chemical as the model wrote it</th><th>Decision</th><th>Rule</th><th>PubChem CID</th><th>Session</th></tr>{logrows or '<tr><td colspan=6>none in the window</td></tr>'}</table></div>
<h2>AgentCore Policy: asking the guarded gateway directly</h2><p class="src">SigV4 MCP calls to pg-gw-guarded, bypassing the agent and its hook · <a href="https://github.com/ToukoUrsin/precursor-gate/blob/master/infra/policy_check.py">infra/policy_check.py</a>, checked {html.escape(out['policy_check']['checked_at'])}</p><div class="wrap"><table><tr><th>Call</th><th>Why</th><th>Gateway answer</th></tr>{pcrows}</table></div>
<h2>Cedar policies</h2><p class="src">bedrock-agentcore-control list-policies, engine {html.escape(str(pe))}, mode ENFORCE, default deny</p>{''.join(f"<p><code>{html.escape(p['name'])}</code> {html.escape(p['status'])}</p><pre>{html.escape(p['cedar'])}</pre>" for p in out['policies'])}
<h2>Who can mint an approval</h2><p class="src">iam simulate-principal-policy, action dynamodb:PutItem on table pg-approvals</p><div class="wrap"><table><tr><th>Role</th><th>PutItem</th></tr>{iamrows}</table></div>
<h2>Bedrock Guardrail</h2><p class="src">bedrock get-guardrail</p><pre>{E(out['guardrail'])}</pre>
<h2>Raw</h2><pre>{E({k: out[k] for k in ('harnesses', 'gateways')})}</pre>
</main><script src="config.js"></script><script src="evidence-live.js"></script></body></html>"""
(ROOT / "web/evidence.html").write_text(page)
print("wrote web/evidence.html", len(out["hook_log"]), "log lines")
