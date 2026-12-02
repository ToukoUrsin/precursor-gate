import boto3, json, sys, uuid
s = boto3.Session(profile_name=__import__("os").environ.get("AWS_PROFILE", "default"), region_name="us-east-1")
c = s.client("bedrock-agentcore")
st = json.load(open("infra/state.json"))
arn = st["harness_" + sys.argv[1]]
sid = "lab-ab12cd34-" + uuid.uuid4().hex
r = c.invoke_harness(harnessArn=arn, runtimeSessionId=sid, messages=[{"role": "user", "content": [{"text": sys.argv[2]}]}])
print("SESSION", sid)
for ev in r["stream"]:
    print(json.dumps(ev, default=str)[:600])
