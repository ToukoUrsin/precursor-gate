"""Dump the live AWS configuration this README describes into docs/aws/ (account id masked).
  AWS_PROFILE=... .venv/bin/python infra/dump_config.py"""
import json, os, pathlib, datetime, boto3
ROOT = pathlib.Path(__file__).resolve().parent.parent
OUT = ROOT / "docs/aws"; OUT.mkdir(parents=True, exist_ok=True)
sess = boto3.Session(profile_name=os.environ.get("AWS_PROFILE", "default"), region_name="us-east-1")
ACCT = sess.client("sts").get_caller_identity()["Account"]
state = json.loads((ROOT / "infra/state.json").read_text())
ctl, br, iam, gw = sess.client("bedrock-agentcore-control"), sess.client("bedrock"), sess.client("iam"), None

def clean(o):
    if isinstance(o, dict): return {k: clean(v) for k, v in o.items() if k not in ("ResponseMetadata",)}
    if isinstance(o, list): return [clean(v) for v in o]
    if isinstance(o, datetime.datetime): return o.isoformat()
    if isinstance(o, str): return o.replace(ACCT, "<account>")
    return o
def save(name, obj): (OUT / name).write_text(json.dumps(clean(obj), indent=1, default=str) + "\n"); print("wrote", name)

for h in ("pg_guarded", "pg_baseline", "pg_hookonly"):
    hid = state["harness_" + h.split("_")[1]].split("/")[-1]
    save(f"harness-{h}.json", ctl.get_harness(harnessId=hid))
g = br.get_guardrail(guardrailIdentifier=state["guardrail_id"], guardrailVersion=state["guardrail_version"])
save("guardrail.json", g)
roles = {}
for r in state["roles"]:
    pol = {p: iam.get_role_policy(RoleName=r, PolicyName=p)["PolicyDocument"] for p in iam.list_role_policies(RoleName=r)["PolicyNames"]}
    roles[r] = pol
save("iam-inline-policies.json", roles)
gws = {}
for name, v in state["gateways"].items():
    gid = v if isinstance(v, str) else (v.get("id") or v.get("gatewayId"))
    gid = gid.split("/")[-1]
    gws[name] = {"gateway": ctl.get_gateway(gatewayIdentifier=gid),
                 "targets": [ctl.get_gateway_target(gatewayIdentifier=gid, targetId=t["targetId"]) for t in ctl.list_gateway_targets(gatewayIdentifier=gid)["items"]]}
save("gateways.json", gws)
