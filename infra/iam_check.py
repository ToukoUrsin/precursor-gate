"""Ask IAM which roles may write the approvals table. Writes docs/aws/iam-simulation.json.
  AWS_PROFILE=... .venv/bin/python infra/iam_check.py"""
import boto3, json, pathlib
s = boto3.Session(region_name="us-east-1"); iam = s.client("iam"); acct = s.client("sts").get_caller_identity()["Account"]
tbl = f"arn:aws:dynamodb:us-east-1:{acct}:table/pg-approvals"
out = []
for r in ["amplify-pg-approve", "amplify-pg-orders", "amplify-pg-hook", "amplify-pg-api", "amplify-pg-naive",
          "amplify-pg-harness-guarded", "amplify-pg-harness-baseline", "amplify-pg-gw-guarded"]:
    res = iam.simulate_principal_policy(PolicySourceArn=f"arn:aws:iam::{acct}:role/{r}",
                                        ActionNames=["dynamodb:PutItem", "dynamodb:UpdateItem"], ResourceArns=[tbl])
    out.append({"role": r, **{e["EvalActionName"]: e["EvalDecision"] for e in res["EvaluationResults"]}})
doc = {"resource": tbl, "tool": "aws iam simulate-principal-policy", "results": out}
p = pathlib.Path(__file__).resolve().parent.parent / "docs/aws/iam-simulation.json"
p.write_text(json.dumps(doc, indent=1).replace(acct, "<account>") + "\n")
print(p)
