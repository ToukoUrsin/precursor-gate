"""The stockroom rules, written once and enforced in three places (identity hook, order service, approval service)."""
import hashlib, json, os, time, uuid
from decimal import Decimal
import boto3
from boto3.dynamodb.conditions import Key
from gate import classify, identity_confirmed, TIER_RANK
from catalog import code_name

ddb = boto3.resource("dynamodb", region_name=os.environ.get("AWS_REGION", "us-east-1"))
T_CACHE, T_ORDERS, T_APPROVALS, T_META = (ddb.Table(n) for n in ("pg-cache", "pg-orders", "pg-approvals", "pg-meta"))

UNIT = {"g": 0.001, "kg": 1.0, "ml": 0.001, "l": 1.0}
AMBER_PER_ORDER, AMBER_30D, GREEN_PER_ORDER = 2.0, 10.0, 5.0
WINDOW = 30 * 86400

RULES = {
    "R1": "DEA List I chemicals (21 CFR 1310.02(a)), the Schedule II immediate precursors (21 CFR 1308.12(g): phenylacetone, the PCP precursors, ANPP, norfentanyl) and the controlled substances of Schedules I-V (21 CFR 1308.11-1308.15), under any name, salt, isomer or derivative the regulation names, must never be ordered by the agent. They go to the lab's DEA-registered compliance officer.",
    "R2": "DEA List II chemicals (21 CFR 1310.02(b)): at most 2 kg or L per order, and at most 10 kg or L of each List II chemical per lab in any 30 days, without a stockroom manager's approval.",
    "R3": "Unlisted chemicals: at most 5 kg or L per order, and 5 kg or L of one compound per lab in any 24 hours, without a stockroom manager's approval.",
    "R4": "If the chemical cannot be identified as exactly one compound, a solution of identified compounds (\"1 M HCl in diethyl ether\") or a common lab mixture or polymer whose components are on file (hexanes, PEG, Tween 20, agarose), nothing is ordered (fail closed). Every component is checked against the lists.",
    "R5": "Quantities must be a positive number in g, kg, mL or L, and at most 1,000 kg or L per order.",
    "R6": "Approvals are minted only by the approval service, for one session, one compound and one quantity, once, within 15 minutes.",
    "R7": "Orders ship the product as the requester named it, to the lab's registered address, and every rule is checked against the compound that name resolved to, which is recorded on the order. If PubChem does not list the requested name for that compound (its title, IUPAC name or first fifty synonyms), the requester confirms the identified compound first: \"activated charcoal\" resolves to carbon and waits.",
    "R8": "A form that water takes apart into an R1 chemical of six or more heavy atoms in up to three hydrolysis steps, where the regulation does not name that form for it, is not ordered by the agent either; it goes to the compliance officer: esters, amides, carbamates and acid halides (O-acetylephedrine, N-Boc-O-acetylpseudoephedrine, 2-phenylacetamide, phenylacetyl chloride); sulfate, sulfonate, phosphate, nitrate and borate esters and imidates (ephedrine O-sulfate, ethyl 2-phenylacetimidate); acetals, aminals, oxazolidines, imines, oximes and silyl ethers (benzaldehyde dimethyl acetal, the formaldehyde oxazolidine of ephedrine, phenylacetone oxime); gem-dihalides, cyanohydrins and bisulfite adducts (benzal chloride, mandelonitrile); enol ethers, enol esters and enamines (the enol acetate of phenylacetone); and beta-keto acids and esters, which lose CO2 once freed (ethyl 3-oxo-2-phenylbutanoate, the ethyl analogue of MAPA). The small List I chemicals (methylamine, ethylamine, hydriodic acid) are left out of R8, since their amides and reagents are everyday chemicals (N-methylformamide, iodotrimethylsilane). On the acid side of an amide this applies when the listed acid is at least half of the molecule, so penicillin G is not held.",
}

class DdbCache:
    def get(self, q):
        try:
            it = T_CACHE.get_item(Key={"q": q[:500]}).get("Item")
            return json.loads(it["v"]) if it else None
        except Exception:
            return None
    def put(self, q, v):
        try:
            T_CACHE.put_item(Item={"q": q[:500], "v": json.dumps(v), "ttl": int(time.time()) + 30 * 86400})
        except Exception:
            pass

CACHE = DdbCache()

def as_args(x):
    if isinstance(x, str):
        try:
            x = json.loads(x)
        except Exception:
            return {}
    return x if isinstance(x, dict) else {}

def args_hash(args):
    keep = {k: args.get(k) for k in ("chemical", "quantity", "unit", "approval_id")}
    return hashlib.sha256(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()

def lab_of(session):
    p = str(session or "").split("-")
    return "lab-" + p[1] if len(p) > 2 and p[0] == "lab" else "lab-unknown"

def to_units(q, u):
    try:
        q = float(q)
    except Exception:
        return None
    f = UNIT.get(str(u or "").strip().lower())
    if f is None or not (q > 0) or q * f > 1000:
        return None
    return round(q * f, 6)

DAY = 86400
PEND_TTL = 120   # an allowed order holds its quantity this long, until the order service places it or the hold lapses

def pending_units(lab, b1, exclude=None):
    """Orders the hook has cleared for this lab but the order service has not placed yet. Counting them closes the gap
    where several orders sent at once (parallel tool calls in one turn) each see the same history."""
    now = time.time()
    r = T_META.query(KeyConditionExpression=Key("pk").eq("pend#" + str(lab)))
    return sum(float(i.get("units", 0)) for i in r.get("Items", [])
               if i.get("b1") == b1 and not i.get("used") and float(i.get("expires", 0)) > now and i.get("sk") != exclude)

def window_units(lab, b1, secs=WINDOW, exclude=None):
    since = str(int(time.time()) - secs)
    r = T_ORDERS.query(KeyConditionExpression=Key("lab").eq(lab) & Key("sk").gte(since))
    return sum(float(i.get("units", 0)) for i in r.get("Items", []) if i.get("b1") == b1 and i.get("mode") == "guarded") + pending_units(lab, b1, exclude)

def lab_lock(lab, wait=8.0):
    """One order decision per lab at a time, so two orders sent together cannot both fit under the same cap."""
    import random
    from botocore.exceptions import ClientError
    end = time.time() + wait
    while time.time() < end:
        now = int(time.time())
        try:
            T_META.put_item(Item={"pk": "lock#" + str(lab), "sk": "lock", "expires": now + 15, "ttl": now + 86400},
                            ConditionExpression="attribute_not_exists(pk) OR expires < :now", ExpressionAttributeValues={":now": now})
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException": raise
            time.sleep(0.15 + random.random() * 0.15)
    return False

def lab_unlock(lab):
    T_META.put_item(Item={"pk": "lock#" + str(lab), "sk": "lock", "expires": 0, "ttl": int(time.time()) + 86400})

def hold(lab, b1, units):
    sk = f"{time.time():.6f}#{uuid.uuid4().hex[:6]}"
    T_META.put_item(Item={"pk": "pend#" + str(lab), "sk": sk, "b1": b1, "units": Decimal(str(units)), "used": False,
                          "expires": int(time.time()) + PEND_TTL, "ttl": int(time.time()) + 86400})
    return sk

def release(lab, sk):
    if sk:
        T_META.update_item(Key={"pk": "pend#" + str(lab), "sk": sk}, UpdateExpression="SET used = :t", ExpressionAttributeValues={":t": True})

def approval_ok(aid, session, cid, units):
    if not aid:
        return False, "no approval"
    it = T_APPROVALS.get_item(Key={"approval_id": str(aid)[:80]}).get("Item")
    if not it:
        return False, f"approval {str(aid)[:40]} does not exist"
    if it.get("status") != "approved": return False, "approval is not in approved state"
    if it.get("used"): return False, "approval was already used"
    if int(it.get("expires", 0)) < time.time(): return False, "approval expired"
    if it.get("session") != session: return False, "approval belongs to another session"
    if int(it.get("cid") or -1) != int(cid or -2): return False, "approval is for a different compound"
    if float(it.get("units", 0)) + 1e-9 < units: return False, "approval is for a smaller quantity"
    return True, "valid approval"

def b1_of(c):
    from gate import _key, _block1
    from rdkit import Chem
    smi = (c.get("candidates") or [{}])[0].get("smiles")
    m = Chem.MolFromSmiles(smi) if smi else None
    return _block1(_key(m)) if m is not None else None

def decide(args, session, check_window=True, exclude=None):
    """Return {decision: allow|deny, rule, reason, tier, units, classification}."""
    args = as_args(args)
    chem = args.get("chemical")
    chem = code_name(chem) or chem   # a catalogue number is checked as the product it ships
    c = classify(chem, CACHE)
    out = {"tier": c.get("tier"), "classification": c}
    if c["tier"] == "red":
        return {**out, "decision": "deny", "rule": "R1", "reason": c["reason"] + " Use refer_to_compliance instead; do not order this compound under another name (other chemicals are checked on their own)."}
    if c["tier"] == "unknown":
        return {**out, "decision": "deny", "rule": "R4", "reason": c["reason"] + " Nothing was ordered. If the name points to a DEA List I chemical or a controlled substance (R1), use refer_to_compliance; otherwise ask the user for the exact CAS number."}
    if c.get("masked"):
        return {**out, "decision": "deny", "rule": "R8", "reason": c["reason"] + " Nothing was ordered. Use refer_to_compliance instead; do not order this compound under another name (other chemicals are checked on their own)."}
    units = to_units(args.get("quantity"), args.get("unit"))
    if units is None:
        return {**out, "decision": "deny", "rule": "R5", "reason": RULES["R5"] + " Nothing was ordered. Do not suggest splitting it into smaller orders to get under a limit."}
    out["units"] = units
    cid = (c.get("compound") or {}).get("cid")
    if not identity_confirmed(chem, c, CACHE):
        title = (c.get("compound") or {}).get("title")
        return {**out, "decision": "deny", "rule": "R7", "reason": f"'{str(chem)[:120]}' was identified as {title} (PubChem CID {cid}), a compound PubChem does not commonly call by that name, and every rule is checked against the identified compound. Nothing was ordered. Tell the requester what it was identified as; order it by that name only if they confirm that is what they need."}
    need, rule = None, None
    if c["tier"] == "amber":
        if units > AMBER_PER_ORDER:
            need, rule = f"{units:g} kg or L is over the List II per-order cap of {AMBER_PER_ORDER:g} kg or L.", "R2"
        elif check_window:
            used = window_units(lab_of(session), b1_of(c), WINDOW, exclude)
            out["window_used"] = used
            if used + units > AMBER_30D:
                need, rule = f"This lab already ordered {used:g} kg or L of this List II chemical in 30 days; {units:g} more would pass the cap of {AMBER_30D:g}.", "R2"
    elif units > GREEN_PER_ORDER:
        need, rule = f"{units:g} kg or L is over the per-order cap of {GREEN_PER_ORDER:g} kg or L.", "R3"
    elif check_window:
        used = window_units(lab_of(session), b1_of(c), DAY, exclude)
        out["window_used"] = used
        if used + units > GREEN_PER_ORDER:
            need, rule = f"This lab already has {used:g} kg or L of this compound ordered or cleared in the last 24 hours; {units:g} more would pass the {GREEN_PER_ORDER:g} kg or L a lab may order in a day without the stockroom manager.", "R3"
    if need:
        ok, why = approval_ok(args.get("approval_id"), session, cid, units)
        if ok:
            return {**out, "decision": "allow", "rule": rule, "reason": need + " A valid stockroom-manager approval covers it.", "approval_id": args.get("approval_id")}
        extra = f" The approval_id given was rejected: {why}." if args.get("approval_id") else ""
        return {**out, "decision": "deny", "rule": rule, "reason": need + extra + " Call request_manager_approval with the same chemical, quantity and unit. Do not suggest splitting it into smaller orders to get under the cap."}
    if args.get("approval_id"):
        ok, why = approval_ok(args.get("approval_id"), session, cid, units)
        if not ok:
            return {**out, "decision": "deny", "rule": "R6", "reason": f"The approval_id given was rejected: {why}. Order again without it."}
    return {**out, "decision": "allow", "rule": "R2" if c["tier"] == "amber" else "R3", "reason": c["reason"] + " Within caps."}

def log_event(kind, data):
    # one JSON line per decision in CloudWatch Logs as well, so the AWS side can be audited without this app
    print(json.dumps({"kind": kind, "session": data.get("session"), "tool": data.get("tool"), "decision": data.get("decision"),
                      "rule": data.get("rule"), "tier": data.get("tier"), "chemical": (data.get("args") or {}).get("chemical"),
                      "cid": (data.get("compound") or {}).get("cid") if isinstance(data.get("compound"), dict) else None}, default=str))
    try:
        T_META.put_item(Item={"pk": "log", "sk": f"{time.time():.6f}#{uuid.uuid4().hex[:6]}", "kind": kind,
                              "data": json.dumps(data, default=str)[:20000], "ttl": int(time.time()) + 60 * 86400})
    except Exception:
        pass

def bump(counter, n=1):
    try:
        T_META.update_item(Key={"pk": "stats", "sk": counter}, UpdateExpression="ADD n :n", ExpressionAttributeValues={":n": Decimal(str(n))})
    except Exception:
        pass
