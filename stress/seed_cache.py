import json, time, boto3, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
d = json.loads((ROOT / "stress/out/pubchem_cache.json").read_text())
t = boto3.Session(profile_name=__import__("os").environ.get("AWS_PROFILE", "default"), region_name="us-east-1").resource("dynamodb").Table("pg-cache")
with t.batch_writer() as b:
    for q, v in d.items():
        b.put_item(Item={"q": q[:500], "v": json.dumps(v), "ttl": int(time.time()) + 30 * 86400})
print(len(d))
