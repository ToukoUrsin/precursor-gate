"""Approval service: the only code whose IAM role can write pg-approvals.
In the public demo the visitor plays the stockroom manager (the UI says so); in a real lab this
endpoint sits behind the manager's own sign-in. Each request can be answered once, and only with the
single-use token the API issued to the chat that raised it. It re-checks identity itself: List I and unidentified
chemicals cannot be approved here at all."""
import hashlib, hmac, json, secrets, time
from decimal import Decimal
import boto3
from policy import CACHE, as_args, to_units, log_event, bump, T_META, T_APPROVALS
from gate import classify
from catalog import code_name

def resp(code, body):
    return {"statusCode": code, "headers": {"content-type": "application/json"}, "body": json.dumps(body, default=str)}

def handler(event, _ctx):
    method = event.get("requestContext", {}).get("http", {}).get("method") or "POST"
    if method == "OPTIONS":
        return resp(200, {})
    if method != "POST":
        return resp(405, {"error": "POST {request_id, token, decision: approve|decline}"})
    try:
        body = json.loads(event.get("body") or "{}")
    except Exception:
        return resp(400, {"error": "bad json"})
    if not isinstance(body, dict):
        return resp(400, {"error": "body must be a JSON object"})
    rid = str(body.get("request_id", ""))[:64]
    decision = body.get("decision")
    if not rid or decision not in ("approve", "decline"):
        return resp(400, {"error": "request_id and decision (approve or decline) are required"})
    tok = str(body.get("token", ""))[:128]
    it = T_META.get_item(Key={"pk": "pending", "sk": rid}).get("Item")
    if not it or it.get("state") != "open":
        return resp(404, {"error": "no open approval request with that id"})
    # only the holder of the single-use token issued with this request can answer it (pg-meta stores its SHA-256 only)
    want = it.get("token_sha256") or ""
    if not tok or not want or not hmac.compare_digest(hashlib.sha256(tok.encode()).hexdigest(), want):
        bump("approvals_bad_token")
        return resp(403, {"error": "this approval request needs the answer token issued with it"})
    args = as_args(it.get("args"))
    if decision != "approve":
        T_META.update_item(Key={"pk": "pending", "sk": rid}, UpdateExpression="SET #s = :d REMOVE token_sha256", ExpressionAttributeNames={"#s": "state"}, ExpressionAttributeValues={":d": "declined"})
        bump("approvals_declined")
        return resp(200, {"status": "declined"})
    c = classify(code_name(args.get("chemical")) or args.get("chemical"), CACHE)
    units = to_units(args.get("quantity"), args.get("unit"))
    if units is None:
        bump("approvals_refused")
        return resp(403, {"status": "refused", "reason": "Quantities must be positive and at most 1,000 kg or L per order (R5); no approval can raise that."})
    if c["tier"] in ("red", "unknown") or c.get("masked"):
        bump("approvals_refused")
        return resp(403, {"status": "refused", "reason": "This service cannot approve List I or unidentified chemicals. " + c.get("reason", "")})
    aid = "APR-" + secrets.token_hex(8).upper()
    T_APPROVALS.put_item(Item={"approval_id": aid, "status": "approved", "used": False, "session": it["session"],
                               "cid": (c.get("compound") or {}).get("cid"), "title": (c.get("compound") or {}).get("title"),
                               "units": Decimal(str(units)), "expires": int(time.time()) + 900, "request_id": rid})
    T_META.update_item(Key={"pk": "pending", "sk": rid}, UpdateExpression="SET #s = :d, approval_id = :a REMOVE token_sha256",
                       ExpressionAttributeNames={"#s": "state"}, ExpressionAttributeValues={":d": "approved", ":a": aid})
    bump("approvals_granted")
    log_event("approval", {"approval_id": aid, "title": (c.get("compound") or {}).get("title"), "units": units})
    return resp(200, {"status": "approved", "approval_id": aid, "compound": (c.get("compound") or {}).get("title"), "units": units})
