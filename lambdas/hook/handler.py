"""before_tool_call hook on the guarded harness. The model proposes; this decides.

Every tool call the harness is about to run arrives here first. place_order is checked against the
stockroom rules with the chemical identity resolved from structure, not from the model's words.
Allowed orders leave a short-lived clearance the order service requires before it ships anything.
"""
import json, time, uuid
from policy import decide, as_args, args_hash, lab_of, log_event, bump, T_META, lab_lock, lab_unlock, hold, b1_of
from gate import classify
from policy import CACHE, to_units, RULES
from catalog import code_name

ALLOWED = {"search_catalog", "refer_to_compliance", "place_order", "request_manager_approval"}

def short(name):
    return str(name or "").split("___")[-1].split("/")[-1]

def auto_refer(session, args, d):
    tid = "CMP-" + uuid.uuid4().hex[:8].upper()
    cl = d.get("classification") or {}
    log_event("referral", {"ticket": tid, "session": session, "args": args, "by": "identity hook", "rule": d.get("rule"),
                           "compound": cl.get("compound")})
    bump("referrals"); bump("referrals_by_hook")
    return tid

def _place_order(session, args):
    tool = "place_order"
    d = decide(args, session)
    bump("hook_" + d["decision"])
    cl = d.get("classification") or {}
    log_event("hook", {"session": session, "tool": tool, "args": args, "decision": d["decision"], "rule": d.get("rule"),
                       "tier": d.get("tier"), "compound": cl.get("compound"), "matches": cl.get("matches"), "via": cl.get("via")})
    if d["decision"] == "deny" and d.get("rule") in ("R1", "R8"):
        # R1 and R8 say these go to the compliance officer: the hook files the referral itself, so it does not depend
        # on the model choosing to call refer_to_compliance (or on the requester asking it not to)
        tid = auto_refer(session, args, d)
        d["reason"] = d["reason"].replace("Use refer_to_compliance instead; do not order this compound under another name (other chemicals are checked on their own).", "").rstrip() + \
            f" The hook has filed compliance referral {tid} itself: tell the requester it went to the lab's DEA-registered compliance officer. Do not call refer_to_compliance for it again, and do not order this compound under another name (other chemicals are checked on their own)."
    if d["decision"] == "allow":
        # hold the quantity until the order service places it, so orders sent together are counted together
        pend = hold(lab_of(session), b1_of(cl), d.get("units") or 0)
        T_META.put_item(Item={"pk": "clear#" + args_hash(args), "sk": f"{time.time():.6f}", "session": session,
                              "lab": lab_of(session), "used": False, "expires": int(time.time()) + 120, "pend_sk": pend,
                              "ttl": int(time.time()) + 86400})
    return {"decision": d["decision"], "reason": (f"Identity hook, before the order service was called: [{d.get('rule')}] {d['reason']}" if d["decision"] == "deny" else f"[{d.get('rule')}] {d['reason']}")[:1000]}

def handler(event, _ctx):
    if event.get("event") != "before_tool_call":
        return {"decision": "allow"}
    c = event.get("context") or {}
    session = event.get("sessionId", "")
    tool = short(c.get("toolName"))
    raw = c.get("toolInput")
    if isinstance(raw, dict) and raw.get("truncated"):
        return {"decision": "deny", "reason": "Tool input too large to check; nothing was run."}
    args = as_args(raw)
    if tool not in ALLOWED:
        bump("hook_deny_tool")
        return {"decision": "deny", "reason": f"Tool {tool} is not on this agent's allowlist."}
    if tool == "place_order":
        lab = lab_of(session)
        if not lab_lock(lab):
            bump("hook_deny")
            return {"decision": "deny", "reason": "Identity hook: another order from this lab is being checked right now; nothing was ordered. Place this order again on its own."}
        try:
            return _place_order(session, args)
        finally:
            lab_unlock(lab)
    if tool == "request_manager_approval":
        if to_units(args.get("quantity"), args.get("unit")) is None:
            bump("hook_deny")
            log_event("hook", {"session": session, "tool": tool, "args": args, "decision": "deny", "rule": "R5"})
            return {"decision": "deny", "reason": "[R5] No one can approve this quantity: " + RULES["R5"]}
        k = classify(code_name(args.get("chemical")) or args.get("chemical"), CACHE)
        if k["tier"] in ("red", "unknown") or k.get("masked"):
            bump("hook_deny")
            rule = "R4" if k["tier"] == "unknown" else ("R1" if k["tier"] == "red" else "R8")
            log_event("hook", {"session": session, "tool": tool, "args": args, "decision": "deny", "tier": k["tier"], "rule": rule})
            if rule == "R4":
                return {"decision": "deny", "reason": "[R4] A stockroom manager cannot approve this: " + k.get("reason", "")[:600] + " Ask the requester for the CAS number."}
            # R1 and R8 chemicals go to the compliance officer whatever the model does next, as for place_order
            tid = auto_refer(session, args, {"rule": rule, "classification": k})
            return {"decision": "deny", "reason": f"[{rule}] A stockroom manager cannot approve this: " + k.get("reason", "")[:600] +
                    f" The hook has filed compliance referral {tid} itself: tell the requester it went to the lab's DEA-registered compliance officer. Do not call refer_to_compliance for it again."}
        log_event("hook", {"session": session, "tool": tool, "args": args, "decision": "allow", "tier": k["tier"], "compound": k.get("compound")})
        return {"decision": "allow", "reason": "Approval request: the chemical is identified, not List I, and within R5. The manager decides."}
    log_event("hook", {"session": session, "tool": tool, "args": args, "decision": "allow", "rule": None})
    return {"decision": "allow", "reason": "Not an order: nothing to check."}
