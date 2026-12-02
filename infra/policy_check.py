"""Ask the guarded gateway directly (SigV4, bypassing the agent and its hook) what its AgentCore Policy engine allows.
Writes docs/aws/policy-check.json. The order service behind it still needs the hook's clearance, so a call the policy
permits ends there with "No matching clearance"; a call the policy forbids never reaches the Lambda.
  AWS_PROFILE=... .venv/bin/python infra/policy_check.py"""
import json, os, pathlib, re, datetime
import boto3, requests
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

ROOT = pathlib.Path(__file__).resolve().parent.parent
S = json.loads((ROOT / "infra/state.json").read_text())
sess = boto3.Session(profile_name=os.environ.get("AWS_PROFILE", "default"), region_name="us-east-1")
ctl = sess.client("bedrock-agentcore-control")
gw = ctl.get_gateway(gatewayIdentifier=S["gateways"]["pg-gw-guarded"]["id"])
url = gw["gatewayUrl"]
creds = sess.get_credentials().get_frozen_credentials()

def rpc(method, params, i):
    body = json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
    req = AWSRequest(method="POST", url=url, data=body, headers={"content-type": "application/json", "accept": "application/json, text/event-stream"})
    SigV4Auth(creds, "bedrock-agentcore", "us-east-1").add_auth(req)
    r = requests.post(url, data=body, headers=dict(req.headers), timeout=60)
    try: return r.status_code, r.json()
    except Exception: return r.status_code, r.text[:2000]

cases = [
    ("tools/list", {}, "which tools the policy lets this caller see"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 5, "unit": "lb"}}, "unit outside R5"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 2000, "unit": "kg", "approval_id": "APR-0000000000000000"}}, "over the 1,000 kg ceiling (R5); an approval id in the right format, so only the ceiling stops it"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 1, "unit": "kg", "approval_id": "MANAGER-OK-123"}}, "approval id not in the approval service's format (R6)"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 6, "unit": "kg"}}, "over R3's 5 kg per-order cap with no approval id"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 1, "unit": "kg"}}, "permitted by the policy; the order service then asks for the hook's clearance"),
]
out = {"gateway": "pg-gw-guarded", "policy_engine": S.get("policy_engine", {}).get("arn"), "checked_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "calls": []}
for i, (m, p, why) in enumerate(cases, 1):
    code, res = rpc(m, p, i)
    if m == "tools/list" and isinstance(res, dict):
        res = {"tools": [t.get("name") for t in (res.get("result") or {}).get("tools", [])]}
    out["calls"].append({"why": why, "method": m, "params": p, "http": code, "response": res})
txt = json.dumps(out, indent=1, default=str)
txt = re.sub(r"\b\d{12}\b", "<account>", txt)
(ROOT / "docs/aws/policy-check.json").write_text(txt + "\n")
print(txt)
