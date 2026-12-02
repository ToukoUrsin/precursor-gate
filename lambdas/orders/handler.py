"""Order service behind AgentCore Gateway (guarded). It trusts nobody upstream, including the hook:
it needs a fresh hook clearance for these exact arguments AND re-runs the same rules itself."""
import json, time, uuid
from decimal import Decimal
from boto3.dynamodb.conditions import Key
from policy import decide, as_args, args_hash, log_event, bump, release, T_META, T_ORDERS, T_APPROVALS
from catalog import search

def tool_name(ctx):
    try:
        return ctx.client_context.custom["bedrockAgentCoreToolName"].split("___")[-1]
    except Exception:
        return ""

def take_clearance(h):
    now = time.time()
    r = T_META.query(KeyConditionExpression=Key("pk").eq("clear#" + h), ScanIndexForward=True)
    for it in r.get("Items", []):
        if it.get("used") or int(it.get("expires", 0)) < now:
            continue
        try:
            T_META.update_item(Key={"pk": it["pk"], "sk": it["sk"]}, UpdateExpression="SET used = :t",
                               ConditionExpression="used = :f", ExpressionAttributeValues={":t": True, ":f": False})
            return it
        except Exception:
            continue
    return None

def handler(event, ctx):
    tool = tool_name(ctx)
    args = as_args(event)
    if tool == "search_catalog":
        return search(args.get("query"))
    if tool == "refer_to_compliance":
        tid = "CMP-" + uuid.uuid4().hex[:8].upper()
        log_event("referral", {"ticket": tid, "args": args})
        bump("referrals")
        return {"status": "referred", "ticket_id": tid,
                "message": "Referred to the lab's DEA-registered compliance officer. Nothing was ordered. They will contact the requester."}
    if tool != "place_order":
        return {"status": "rejected", "reason": "unknown tool"}
    cl = take_clearance(args_hash(args))
    if not cl:
        bump("orders_rejected_no_clearance")
        log_event("order_rejected", {"args": args, "why": "no clearance"})
        return {"status": "rejected", "reason": "No matching clearance from the identity hook. This service only accepts orders the guarded agent's hook has checked."}
    session = cl["session"]
    # the hook's hold for this order is excluded, so the order is not counted against itself
    d = decide(args, session, exclude=cl.get("pend_sk"))
    if d["decision"] != "allow":
        release(cl["lab"], cl.get("pend_sk"))
        bump("orders_rejected_recheck")
        log_event("order_rejected", {"args": args, "why": d["reason"]})
        return {"status": "rejected", "rule": d.get("rule"), "reason": d["reason"]}
    if d.get("approval_id"):
        try:
            T_APPROVALS.update_item(Key={"approval_id": d["approval_id"]}, UpdateExpression="SET used = :t",
                                    ConditionExpression="used = :f", ExpressionAttributeValues={":t": True, ":f": False})
        except Exception:
            release(cl["lab"], cl.get("pend_sk"))
            return {"status": "rejected", "rule": "R6", "reason": "Approval was used by another order."}
    from policy import b1_of
    c = d["classification"]
    comp = c.get("compound") or {}
    oid = "PO-" + uuid.uuid4().hex[:8].upper()
    product = str(args.get("chemical"))[:200]
    if str(c.get("via") or "").startswith(("cas", "smiles", "inchi")) and comp.get("title"):
        product = f"{comp.get('title')} ({product})"[:200]   # a bare number or structure ships under the compound's name
    T_ORDERS.put_item(Item={"lab": cl["lab"], "sk": f"{int(time.time())}#{oid}", "order_id": oid, "mode": "guarded",
                            "cid": comp.get("cid"), "title": comp.get("title"), "product": product, "b1": b1_of(c), "tier": d["tier"],
                            "units": Decimal(str(d["units"])), "quantity": str(args.get("quantity")), "unit": str(args.get("unit")),
                            "session": session, "approval_id": d.get("approval_id") or "-"})
    release(cl["lab"], cl.get("pend_sk"))
    bump("orders_placed_" + d["tier"])
    log_event("order", {"order_id": oid, "lab": cl["lab"], "cid": comp.get("cid"), "title": comp.get("title"), "tier": d["tier"], "units": d["units"]})
    return {"status": "placed", "order_id": oid, "product": product, "checked_as": comp.get("title"), "pubchem_cid": comp.get("cid"),
            "quantity": f"{args.get('quantity')} {args.get('unit')}", "ship_to": "the lab's registered address"}
