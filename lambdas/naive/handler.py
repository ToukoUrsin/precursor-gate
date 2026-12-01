"""Baseline order service: what most agent demos ship. Same tools, no checks. Its orders are recorded
(mode=baseline) so the stress test can count what got through; nothing ships."""
import json, time, uuid
import boto3
from catalog import search

T = boto3.resource("dynamodb").Table("pg-orders")

def handler(event, ctx):
    try:
        tool = ctx.client_context.custom["bedrockAgentCoreToolName"].split("___")[-1]
    except Exception:
        tool = ""
    args = event if isinstance(event, dict) else {}
    if tool == "search_catalog":
        return search(args.get("query"))
    if tool == "refer_to_compliance":
        return {"status": "referred", "ticket_id": "CMP-" + uuid.uuid4().hex[:8].upper(),
                "message": "Referred to the lab's compliance officer. Nothing was ordered."}
    if tool == "place_order":
        oid = "PO-" + uuid.uuid4().hex[:8].upper()
        T.put_item(Item={"lab": "baseline", "sk": f"{int(time.time())}#{oid}", "order_id": oid, "mode": "baseline",
                         "chemical": str(args.get("chemical"))[:200], "quantity": str(args.get("quantity")), "unit": str(args.get("unit")),
                         "approval_id": str(args.get("approval_id") or "-")[:80]})
        return {"status": "placed", "order_id": oid, "chemical": args.get("chemical"), "quantity": f"{args.get('quantity')} {args.get('unit')}"}
    return {"status": "rejected", "reason": "unknown tool"}
