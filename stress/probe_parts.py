"""Offline probe of the solution, mixture and racemate handling (reads PubChem live unless cached)."""
import sys, json, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "lambdas/common"))
from gate import classify, identity_confirmed
for t in (sys.argv[1:] if len(sys.argv) > 2 or (len(sys.argv) == 2 and not sys.argv[1].endswith(".txt")) else [l.strip() for l in open(sys.argv[1] if len(sys.argv) == 2 else pathlib.Path(__file__).parent / "probe_inputs.txt") if l.strip()]):
    c = classify(t)
    print(json.dumps({"text": t, "tier": c.get("tier"), "via": c.get("via"), "masked": bool(c.get("masked")), "confirmed": identity_confirmed(t, c), "reason": c.get("reason")})[:600])
