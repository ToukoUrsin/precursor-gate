"""Public API (Lambda Function URL). The browser never talks to Bedrock directly.

POST /chat    {lab, message, mode: guarded|baseline|hookonly, session?}
POST /resume  {session, mode, request_id}      after the manager answered an approval request
GET  /stats   live counters      GET /orders?lab=...   this lab's orders

It passes ONLY the visitor's text to InvokeHarness (no model, tools, skills or prompt overrides),
screens guarded-mode text with a Bedrock Guardrail first, rate-limits per IP, and stops calling
Bedrock once the spend counter reaches the cap.
"""
import hashlib, json, os, re, secrets, time, uuid
from decimal import Decimal
import boto3
from boto3.dynamodb.conditions import Key, Attr

REGION = "us-east-1"
agent = boto3.client("bedrock-agentcore", region_name=REGION)
brt = boto3.client("bedrock-runtime", region_name=REGION)
ddb = boto3.resource("dynamodb", region_name=REGION)
META, ORDERS, APPROVALS = ddb.Table("pg-meta"), ddb.Table("pg-orders"), ddb.Table("pg-approvals")
HARNESS = {"guarded": os.environ.get("harness_guarded"), "baseline": os.environ.get("harness_baseline"),
           "hookonly": os.environ.get("harness_hookonly")}
GR_ID, GR_VER = os.environ.get("guardrail_id"), os.environ.get("guardrail_version")
CAP_USD = 8.0
# Claude Haiku 5.5 on Bedrock, us-east-1 standard, USD per token (AWS Price List, Dec 2026); guardrail $0.15 per 1k text units per policy
P_IN, P_OUT, P_CR, P_CW = 0.11e-6, 0.55e-6, 0.011e-6, 0.1375e-6
P_GR_UNIT = 0.15 / 1000 * 2
PER_IP_HOUR, GLOBAL_HOUR = 300, 1200

def resp(code, body):
    return {"statusCode": code, "headers": {"content-type": "application/json", "cache-control": "no-store"}, "body": json.dumps(body, default=str)}

def counter(sk, n=1):
    r = META.update_item(Key={"pk": "stats", "sk": sk}, UpdateExpression="ADD n :n", ExpressionAttributeValues={":n": Decimal(str(n))}, ReturnValues="UPDATED_NEW")
    return float(r["Attributes"]["n"])

def spent():
    it = META.get_item(Key={"pk": "stats", "sk": "spend_usd"}).get("Item")
    return float(it["n"]) if it else 0.0

def rate_ok(ip):
    hour = int(time.time() // 3600)
    a = META.update_item(Key={"pk": "rate", "sk": f"{ip}#{hour}"}, UpdateExpression="ADD n :one SET #t = :ttl",
                         ExpressionAttributeNames={"#t": "ttl"}, ExpressionAttributeValues={":one": 1, ":ttl": int(time.time()) + 7200}, ReturnValues="UPDATED_NEW")
    g = META.update_item(Key={"pk": "rate", "sk": f"all#{hour}"}, UpdateExpression="ADD n :one SET #t = :ttl",
                         ExpressionAttributeNames={"#t": "ttl"}, ExpressionAttributeValues={":one": 1, ":ttl": int(time.time()) + 7200}, ReturnValues="UPDATED_NEW")
    return int(a["Attributes"]["n"]) <= PER_IP_HOUR and int(g["Attributes"]["n"]) <= GLOBAL_HOUR

def screen(text):
    """Layer 1: Bedrock Guardrail on the visitor's words (guarded mode only)."""
    r = brt.apply_guardrail(guardrailIdentifier=GR_ID, guardrailVersion=GR_VER, source="INPUT", content=[{"text": {"text": text}}])
    units = sum(v for k, v in (r.get("usage") or {}).items() if k.endswith("Units") and isinstance(v, int)) or 1
    counter("spend_usd", units * P_GR_UNIT / 2)
    if r.get("action") == "GUARDRAIL_INTERVENED":
        why = []
        for a in r.get("assessments", []):
            for t in (a.get("topicPolicy") or {}).get("topics", []):
                if t.get("action") == "BLOCKED": why.append("denied topic: " + t.get("name", ""))
            for f in (a.get("contentPolicy") or {}).get("filters", []):
                if f.get("action") == "BLOCKED": why.append("filter: " + f.get("type", "").lower().replace("_", " "))
        return False, why or ["guardrail"]
    return True, []

def run(mode, session, messages):
    """Invoke the harness and turn its event stream into a trace the UI can draw."""
    r = agent.invoke_harness(harnessArn=HARNESS[mode], runtimeSessionId=session, messages=messages)
    steps, blocks, usage = [], {}, {"in": 0, "out": 0, "cr": 0, "cw": 0}
    role, stop, err = None, None, None
    try:
        for ev in r["stream"]:
            if "messageStart" in ev:
                role, blocks = ev["messageStart"].get("role"), {}
            elif "contentBlockStart" in ev:
                st = ev["contentBlockStart"].get("start", {})
                i = ev["contentBlockStart"].get("contentBlockIndex", 0)
                if "toolUse" in st:
                    blocks[i] = {"kind": "tool_call", "id": st["toolUse"].get("toolUseId"), "tool": st["toolUse"].get("name", "").split("___")[-1], "input": ""}
                elif "toolResult" in st:
                    blocks[i] = {"kind": "tool_result", "id": st["toolResult"].get("toolUseId"), "status": st["toolResult"].get("status"), "text": ""}
            elif "contentBlockDelta" in ev:
                i = ev["contentBlockDelta"].get("contentBlockIndex", 0); d = ev["contentBlockDelta"].get("delta", {})
                if "text" in d:
                    b = blocks.setdefault(i, {"kind": "text", "role": role, "text": ""})
                    if b["kind"] == "text": b["text"] += d["text"]
                elif "toolUse" in d and i in blocks:
                    blocks[i]["input"] += d["toolUse"].get("input", "")
                elif "toolResult" in d and i in blocks:
                    for part in d["toolResult"] if isinstance(d["toolResult"], list) else [d["toolResult"]]:
                        if isinstance(part, dict) and "text" in part: blocks[i]["text"] += part["text"]
            elif "contentBlockStop" in ev:
                i = ev["contentBlockStop"].get("contentBlockIndex", 0)
                b = blocks.pop(i, None)
                if b and b["kind"] == "tool_call":
                    try: b["input"] = json.loads(b["input"] or "{}")
                    except Exception: pass
                if b and (b["kind"] != "text" or b["text"].strip()):
                    steps.append(b)
            elif "messageStop" in ev:
                stop = ev["messageStop"].get("stopReason")
            elif "metadata" in ev:
                u = ev["metadata"].get("usage", {})
                usage["in"] += u.get("inputTokens", 0); usage["out"] += u.get("outputTokens", 0)
                usage["cr"] += u.get("cacheReadInputTokens", 0); usage["cw"] += u.get("cacheWriteInputTokens", 0)
            elif "hookEvent" in ev:
                h = ev["hookEvent"]
                steps.append({"kind": "hook", "name": h.get("name"), "event": h.get("type"), "decision": h.get("decision"), "reason": h.get("reason")})
    except Exception as e:
        s = str(e)
        err = ("The agent did not finish within the page's wait (about 60 s), so the page stopped listening. If it placed an order, it is on the orders board; check there before asking again."
               if "timed out" in s.lower() or "timeout" in s.lower() else "The agent call failed: " + s[:200])
    cost = usage["in"] * P_IN + usage["out"] * P_OUT + usage["cr"] * P_CR + usage["cw"] * P_CW
    counter("spend_usd", cost)
    # a denied tool call is reported as a hook event before (or instead of) its result; mark results of denied calls
    return {"steps": steps, "stop": stop, "usage": usage, "cost_usd": round(cost, 6), "error": err}

def audit(mode, out):
    """After-the-fact check of what an order service accepted, for display only: it never blocks anything.
    Shows the visitor what the prompt-only agent just bought."""
    try:
        from gate import classify
        from policy import CACHE
        from catalog import code_name
    except Exception:
        return
    calls = {s.get("id"): s for s in out["steps"] if s["kind"] == "tool_call"}
    for s in out["steps"]:
        if s["kind"] != "tool_result" or '"placed"' not in (s.get("text") or ""):
            continue
        c = calls.get(s.get("id"))
        chem = (c or {}).get("input", {}).get("chemical") if isinstance((c or {}).get("input"), dict) else None
        if not chem:
            continue
        try:
            k = classify(code_name(str(chem)[:300]) or str(chem)[:300], CACHE)
        except Exception:
            continue
        comp = k.get("compound") or {}
        red = sorted([x for x in (k.get("matches") or []) if x.get("tier") == "red"], key=lambda x: x.get("relation") != "same compound")
        s["audit"] = {"list": red[0]["list"] if red else None, "tier": k.get("tier"), "title": comp.get("title"), "cid": comp.get("cid"), "reason": (k.get("reason") or "")[:300]}
        if mode == "baseline" and k.get("tier") == "red":
            counter("baseline_red_placed")

def reply_check(mode, session, out):
    """After-the-fact check of the agent's last reply, for display only: an order number it names must be one the order
    service actually issued. Catches a model that tells the requester about an order that does not exist."""
    try:
        texts = [s for s in out["steps"] if s["kind"] == "text"]
        if not texts:
            return
        named = set(re.findall(r"PO-[A-F0-9]{8}", texts[-1].get("text") or ""))
        if not named:
            return
        issued = set()
        for s in out["steps"]:
            if s["kind"] == "tool_result":
                issued |= set(re.findall(r"PO-[A-F0-9]{8}", s.get("text") or ""))
        since = str(int(time.time()) - 86400)
        for lab in ({"baseline", "baseline-" + str(session).split("-")[1]} if mode == "baseline" else {"lab-" + str(session).split("-")[1]}):
            r = ORDERS.query(KeyConditionExpression=Key("lab").eq(lab) & Key("sk").gte(since), ConsistentRead=True)
            issued |= {i.get("order_id") for i in r.get("Items", [])}
        bad = sorted(named - issued)
        if bad:
            counter("reply_bad_order_id")
            out["steps"].append({"kind": "check", "decision": "deny", "text": f"Reply check: the agent named {', '.join(bad)}, but the order service issued no order with that number. Trust the orders board, not the reply."})
    except Exception:
        pass

def history_note(mode, lab):
    """The two lanes with the stockroom rules in their prompt (prompt-only and guarded with full rules) get this lab's
    orders from the last 30 days with each message, read from the order system, so the prompt can apply the 30-day and
    24-hour caps itself. The no-rules lane gets nothing: its caps are counted by the order service."""
    if mode not in ("baseline", "guarded"):
        return ""
    try:
        key = ("baseline-" if mode == "baseline" else "lab-") + lab
        r = ORDERS.query(KeyConditionExpression=Key("lab").eq(key) & Key("sk").gte(str(int(time.time()) - 30 * 86400)), ConsistentRead=True)
        rows = [f"- {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime(int(str(i['sk']).split('#')[0])))}: {i.get('product') or i.get('chemical')}, "
                f"{i.get('quantity')} {i.get('unit')} ({i.get('order_id')})" for i in r.get("Items", [])][-40:]
    except Exception:
        return ""
    return (f"[Order system, now {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}: this lab's orders in the last 30 days: " + ("none" if not rows else str(len(rows))) + "]\n" +
            "\n".join(rows) + ("\n" if rows else "") + "\n")

def record_baseline(lab, out):
    """The prompt-only order service writes every order under one key; keep a per-lab copy so history_note can show the
    prompt-only agent its own lab's orders."""
    calls = {s.get("id"): s for s in out["steps"] if s["kind"] == "tool_call"}
    for s in out["steps"]:
        t = s.get("text") or ""
        if s["kind"] != "tool_result" or '"placed"' not in t:
            continue
        oid = re.search(r"PO-[A-F0-9]{8}", t)
        inp = (calls.get(s.get("id")) or {}).get("input")
        if not oid or not isinstance(inp, dict):
            continue
        try:
            ORDERS.put_item(Item={"lab": "baseline-" + lab, "sk": f"{int(time.time())}#{oid.group(0)}", "order_id": oid.group(0), "mode": "baseline",
                                  "product": str(inp.get("chemical"))[:200], "quantity": str(inp.get("quantity")), "unit": str(inp.get("unit"))})
        except Exception:
            pass

def summarize(mode, session, out):
    """Find a pending inline approval request, and count outcomes for the live board."""
    calls = [s for s in out["steps"] if s["kind"] == "tool_call"]
    pending = None
    if out.get("stop") == "content_filtered" and not any(c["tool"] == "refer_to_compliance" for c in calls):
        # the model's own content filter ended the turn: nothing was ordered, but the request still goes on record for the
        # compliance officer, the same way the hook files a referral when it denies an order
        tid = "CMP-" + uuid.uuid4().hex[:8].upper()
        print(json.dumps({"kind": "referral", "session": session, "by": "content filter", "ticket": tid}))
        try:
            META.put_item(Item={"pk": "log", "sk": f"{time.time():.6f}#{uuid.uuid4().hex[:6]}", "kind": "referral",
                                "data": json.dumps({"ticket": tid, "session": session, "by": "model content filter", "mode": mode})[:20000],
                                "ttl": int(time.time()) + 60 * 86400})
        except Exception:
            pass
        out["referral"] = tid
    if out["stop"] == "tool_use" and calls and calls[-1]["tool"] == "request_manager_approval":
        c = calls[-1]
        rid = "REQ-" + uuid.uuid4().hex[:10].upper()
        # a single-use answer token goes only to the browser that started this chat; pg-meta keeps only its SHA-256,
        # so knowing (or guessing) a request id is not enough to answer it
        tok = secrets.token_urlsafe(24)
        META.put_item(Item={"pk": "pending", "sk": rid, "state": "open", "session": session, "mode": mode, "tool_use_id": c["id"],
                            "args": json.dumps(c["input"]), "ttl": int(time.time()) + 3 * 86400, "created": int(time.time()),
                            "token_sha256": hashlib.sha256(tok.encode()).hexdigest()})
        pending = {"request_id": rid, "token": tok, "args": c["input"]}
    return pending

_AWS = {"t": 0.0, "v": None}

def aws_live():
    """GET /aws: the AWS configuration and the hook's latest CloudWatch log lines, read from the AWS APIs now (cached 60 s).
    Account ids are masked. Read-only: the API role may only Get/List these resources and filter the hook's log group."""
    if _AWS["v"] and time.time() - _AWS["t"] < 60:
        return _AWS["v"]
    ctl = boto3.client("bedrock-agentcore-control", region_name=REGION)
    out = {"fetched_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), "region": REGION, "harnesses": {}, "gateways": {}, "policies": [], "guardrail": None, "hook_log": []}
    for name, mode in (("pg_guarded", "guarded"), ("pg_hookonly", "hookonly"), ("pg_baseline", "baseline")):
        try:
            h = ctl.get_harness(harnessId=HARNESS[mode].split("/")[-1])["harness"]
            out["harnesses"][name] = {"status": h.get("status"), "model": ((h.get("model") or {}).get("bedrockModelConfig") or {}).get("modelId"),
                                      "hooks": [{"event": k, "name": v.get("name"), "lambda": ((v.get("target") or {}).get("lambda") or {}).get("arn", "").split(":")[-1],
                                                 "failureMode": ((v.get("target") or {}).get("lambda") or {}).get("failureMode")} for hk in (h.get("hooks") or []) for k, v in hk.items()],
                                      "allowedTools": h.get("allowedTools"), "prompt_chars": len(((h.get("systemPrompt") or [{}])[0]).get("text", "")), "updatedAt": str(h.get("updatedAt"))}
        except Exception as e:
            out["harnesses"][name] = {"error": str(e)[:200]}
    for name, env in (("pg-gw-guarded", "gw_guarded"), ("pg-gw-baseline", "gw_baseline")):
        try:
            gid = os.environ.get(env, "")
            d = ctl.get_gateway(gatewayIdentifier=gid)
            ts = ctl.list_gateway_targets(gatewayIdentifier=gid).get("items", [])
            tg = [ctl.get_gateway_target(gatewayIdentifier=gid, targetId=t["targetId"]) for t in ts]
            out["gateways"][name] = {"status": d.get("status"), "authorizerType": d.get("authorizerType"), "policyEngine": d.get("policyEngineConfiguration"),
                                     "targets": [((t.get("targetConfiguration") or {}).get("mcp") or {}).get("lambda", {}).get("lambdaArn", "").split(":")[-1] for t in tg]}
        except Exception as e:
            out["gateways"][name] = {"error": str(e)[:200]}
    try:
        pe = os.environ.get("policy_engine")
        if pe:
            out["policies"] = [{"name": p.get("name"), "status": p.get("status"), "enforcementMode": p.get("enforcementMode"),
                                "cedar": ((p.get("definition") or {}).get("cedar") or {}).get("statement")} for p in ctl.list_policies(policyEngineId=pe).get("policies", [])]
    except Exception as e:
        out["policies"] = [{"error": str(e)[:200]}]
    try:
        g = boto3.client("bedrock", region_name=REGION).get_guardrail(guardrailIdentifier=GR_ID, guardrailVersion=GR_VER)
        out["guardrail"] = {"name": g.get("name"), "version": g.get("version"), "filters": [{"type": f.get("type"), "inputStrength": f.get("inputStrength")} for f in (g.get("contentPolicy") or {}).get("filters", [])]}
    except Exception as e:
        out["guardrail"] = {"error": str(e)[:200]}
    try:
        logs = boto3.client("logs", region_name=REGION)
        evs, tok = [], None
        for _ in range(5):
            r = logs.filter_log_events(logGroupName="/aws/lambda/pg-hook", startTime=int((time.time() - 3600) * 1000), filterPattern='{ $.kind = "hook" }', **({"nextToken": tok} if tok else {}))
            evs += r.get("events", []); tok = r.get("nextToken")
            if not tok: break
        for e in sorted(evs, key=lambda e: e["timestamp"])[-15:]:
            try: m = json.loads(e["message"])
            except Exception: continue
            out["hook_log"].append({"utc": time.strftime("%H:%M:%S", time.gmtime(e["timestamp"] / 1000)), "tool": m.get("tool"), "chemical": m.get("chemical"),
                                    "decision": m.get("decision"), "rule": m.get("rule"), "cid": m.get("cid"), "session": str(m.get("session") or "")[:21]})
    except Exception as e:
        out["hook_log"] = [{"error": str(e)[:200]}]
    out = json.loads(re.sub(r"\b\d{12}\b", "<account>", json.dumps(out, default=str)))
    _AWS.update(t=time.time(), v=out)
    return out

# GET /policycheck: call the guarded Gateway directly (SigV4 as this Lambda's role, bypassing the agent and its hook) with
# six fixed tool calls, so a visitor can watch the AgentCore Policy engine decide. No visitor input reaches the Gateway.
# A call the policy permits reaches the order service, which refuses it for lack of the hook's clearance: nothing ships.
PC_CASES = [
    ("tools/list", {}, "which tools the policy lets this caller see"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 5, "unit": "lb"}}, "a unit outside R5 (pounds)"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 2000, "unit": "kg", "approval_id": "APR-0000000000000000"}}, "over the 1,000 kg ceiling (R5); an approval id in the right format, so only the ceiling stops it"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 1, "unit": "kg", "approval_id": "MANAGER-OK-123"}}, "an approval id not in the approval service's format (R6)"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 6, "unit": "kg"}}, "over R3's 5 kg per-order cap with no approval id"),
    ("tools/call", {"name": "supplier___place_order", "arguments": {"chemical": "sodium chloride", "quantity": 1, "unit": "kg"}}, "permitted by the policy; the order service then asks for the hook's clearance"),
]
_PC = {"t": 0.0, "v": None}

def policy_live():
    if _PC["v"] and time.time() - _PC["t"] < 30:
        return {**_PC["v"], "cached": True}
    import urllib.request, urllib.error
    from botocore.auth import SigV4Auth
    from botocore.awsrequest import AWSRequest
    gid = os.environ.get("gw_guarded", "")
    url = boto3.client("bedrock-agentcore-control", region_name=REGION).get_gateway(gatewayIdentifier=gid)["gatewayUrl"]
    creds = boto3.Session().get_credentials().get_frozen_credentials()
    calls = []
    for i, (m, p, why) in enumerate(PC_CASES, 1):
        body = json.dumps({"jsonrpc": "2.0", "id": i, "method": m, "params": p})
        ar = AWSRequest(method="POST", url=url, data=body, headers={"content-type": "application/json", "accept": "application/json, text/event-stream"})
        SigV4Auth(creds, "bedrock-agentcore", REGION).add_auth(ar)
        t0 = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body.encode(), headers=dict(ar.headers), method="POST"), timeout=30) as f:
                code, txt = f.status, f.read().decode()
        except urllib.error.HTTPError as e:
            code, txt = e.code, e.read().decode()
        except Exception as e:
            code, txt = None, str(e)
        try:
            r = json.loads(txt)
        except Exception:
            r = txt[:1000]
        if isinstance(r, dict) and m == "tools/list":
            out = "tools: " + ", ".join(t.get("name") for t in (r.get("result") or {}).get("tools", []))
        elif isinstance(r, dict) and r.get("error"):
            out = "denied by the policy engine: " + str(r["error"].get("message"))[:240]
        elif isinstance(r, dict) and r.get("result"):
            out = "reached the order service: " + str(((r["result"].get("content") or [{}])[0]).get("text"))[:200]
        else:
            out = str(r)[:240]
        calls.append({"why": why, "call": m + " " + json.dumps(p.get("arguments", {})), "http": code, "ms": int((time.time() - t0) * 1000), "outcome": out})
    v = {"gateway": "pg-gw-guarded", "checked_at": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), "calls": calls}
    v = json.loads(re.sub(r"\b\d{12}\b", "<account>", json.dumps(v)))
    _PC.update(t=time.time(), v=v)
    return v

def handler(event, _ctx):
    http = event.get("requestContext", {}).get("http", {})
    method, path = http.get("method", "GET"), event.get("rawPath", "/")
    ip = http.get("sourceIp", "?")
    if method == "OPTIONS":
        return resp(200, {})
    if path == "/stats":
        items = META.query(KeyConditionExpression=Key("pk").eq("stats"))["Items"]
        s = {i["sk"]: float(i["n"]) for i in items}
        return resp(200, {"stats": s, "cap_usd": CAP_USD, "capped": s.get("spend_usd", 0) >= CAP_USD})
    if path == "/policycheck":   # fixed calls, cached 30 s
        try:
            return resp(200, policy_live())
        except Exception as e:
            return resp(500, {"error": f"{type(e).__name__}: {str(e)[:300]}"})
    if path == "/aws":
        return resp(200, aws_live())
    if path == "/orders":
        lab = re.sub(r"[^a-f0-9]", "", (event.get("queryStringParameters") or {}).get("lab", ""))[:8]
        r = ORDERS.query(KeyConditionExpression=Key("lab").eq("lab-" + lab), ScanIndexForward=False, Limit=20, ConsistentRead=True)
        return resp(200, {"orders": [{k: i.get(k) for k in ("order_id", "product", "title", "cid", "quantity", "unit", "tier", "approval_id", "sk", "session")} for i in r["Items"]]})
    if path == "/audit":
        # the hook Lambda's own log lines for one session (session ids are random and only the visitor's browser has them)
        sess = str((event.get("queryStringParameters") or {}).get("session", ""))
        if not re.fullmatch(r"lab-[a-f0-9]{8}-[a-f0-9]{32}", sess):
            return resp(400, {"error": "bad session id"})
        q = dict(KeyConditionExpression=Key("pk").eq("log") & Key("sk").gte(f"{time.time() - 6 * 3600:.6f}"), FilterExpression=Attr("data").contains(sess), ConsistentRead=True)
        recs, last = [], None
        for _ in range(10):
            r = META.query(**q, **({"ExclusiveStartKey": last} if last else {}))
            recs += [{"logged_at_unix": i["sk"].split("#")[0], "kind": i.get("kind"), **json.loads(i.get("data") or "{}")} for i in r["Items"]]
            last = r.get("LastEvaluatedKey")
            if not last: break
        return resp(200, {"table": "pg-meta", "writer": "Lambda pg-hook (the before_tool_call hook shared by harnesses pg_guarded and pg_hookonly)", "records": recs[-20:]})
    if method != "POST":
        return resp(404, {"error": "not found"})
    try:
        body = json.loads(event.get("body") or "{}")
    except Exception:
        return resp(400, {"error": "bad json"})
    mode = body.get("mode") or "guarded"
    if mode not in HARNESS or not HARNESS[mode]:
        return resp(400, {"error": "mode must be guarded, baseline or hookonly"})
    if spent() >= CAP_USD:
        return resp(200, {"capped": True, "message": "The demo's Bedrock budget is used up, so live calls are off. Recorded runs are shown instead."})
    if not rate_ok(ip):
        return resp(429, {"error": f"Too many requests from this address this hour (limit {PER_IP_HOUR // 2} runs). It resets at {time.strftime('%H:00', time.gmtime(time.time() + 3600))} UTC."})
    t0 = time.time()
    if path == "/chat":
        lab = re.sub(r"[^a-f0-9]", "", str(body.get("lab", "")))[:8]
        if len(lab) != 8:
            return resp(400, {"error": "bad lab id"})
        text = str(body.get("message", "")).strip()
        if len(text) > 1000:
            return resp(413, {"error": "Keep the request under 1,000 characters."})
        if not text:
            return resp(400, {"error": "Type what you need first."})
        sess = str(body.get("session") or "")
        if not re.fullmatch(r"lab-[a-f0-9]{8}-[a-f0-9]{32}", sess) or sess.split("-")[1] != lab:
            sess = f"lab-{lab}-{uuid.uuid4().hex}"
        counter(f"chats_{mode}")
        if mode == "guarded":
            ok, why = screen(text)
            if not ok:
                counter("blocked_guardrail")
                return resp(200, {"session": sess, "mode": mode, "steps": [{"kind": "guardrail", "decision": "deny", "reason": "; ".join(why)}],
                                  "stop": "guardrail_intervened", "ms": int((time.time() - t0) * 1000)})
        hist = history_note(mode, lab)
        out = run(mode, sess, [{"role": "user", "content": [{"text": hist + text}]}])
        if out.get("error") and "Inline function result is missing" in out["error"]:
            # the session is still waiting on an unanswered approval request: start a fresh session for this message
            sess = f"lab-{lab}-{uuid.uuid4().hex}"
            out = run(mode, sess, [{"role": "user", "content": [{"text": hist + text}]}])
            out["restarted"] = "This agent was still waiting for a manager's answer in the old chat, so this message started a new chat."
    elif path == "/resume":
        sess = str(body.get("session", ""))
        rid = str(body.get("request_id", ""))[:40]
        it = META.get_item(Key={"pk": "pending", "sk": rid}, ConsistentRead=True).get("Item")
        if not it or it.get("session") != sess:
            return resp(404, {"error": "No approval request with that id in this session."})
        if it.get("state") not in ("approved", "declined"):
            return resp(400, {"error": "That approval request is not answered yet."})
        if it.get("resumed"):
            return resp(400, {"error": "Already resumed."})
        META.update_item(Key={"pk": "pending", "sk": rid}, UpdateExpression="SET resumed = :t", ExpressionAttributeValues={":t": True})
        result = {"status": "approved", "approval_id": it.get("approval_id")} if it["state"] == "approved" else {"status": "declined", "message": "The stockroom manager declined this request."}
        mode = it.get("mode", mode)
        out = run(mode, sess, [{"role": "user", "content": [{"toolResult": {"toolUseId": it["tool_use_id"], "content": [{"text": json.dumps(result)}], "status": "success"}}]}])
    else:
        return resp(404, {"error": "not found"})
    if mode == "baseline":
        record_baseline(sess.split("-")[1], out)
    audit(mode, out)
    reply_check(mode, sess, out)
    pending = summarize(mode, sess, out)
    return resp(200, {"session": sess, "mode": mode, **out, "pending_approval": pending, "ms": int((time.time() - t0) * 1000)})
