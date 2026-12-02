// Live view: GET {api}/aws reads the AWS APIs on each request (cached 60 s on the server). Falls back to the snapshot below.
(function () {
  const box = document.getElementById("live"), st = document.getElementById("live-status");
  const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const table = (head, rows) => '<div class="wrap"><table><tr>' + head.map(h => "<th>" + esc(h) + "</th>").join("") + "</tr>" + rows.join("") + "</table></div>";
  fetch(window.PG.api.replace(/\/$/, "") + "/aws").then(r => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); }).then(d => {
    st.textContent = "Read from the AWS APIs at " + d.fetched_at + ", region " + d.region + ", account id masked. Refreshes at most once a minute.";
    const h = Object.entries(d.harnesses).map(([n, x]) => "<tr><td><code>" + esc(n) + "</code></td><td>" + esc(x.status || x.error) + "</td><td>" +
      ((x.hooks || []).map(k => "<b>" + esc(k.name) + "</b> (" + esc(k.event) + "), failureMode <b>" + esc(k.failureMode) + "</b>, Lambda " + esc(k.lambda)).join("<br>") || "none") +
      "</td><td>" + esc((x.prompt_chars || 0).toLocaleString()) + " chars</td><td><code>" + esc(x.model) + "</code></td></tr>");
    const g = Object.entries(d.gateways).map(([n, x]) => "<tr><td><code>" + esc(n) + "</code></td><td>" + esc(x.authorizerType || x.error) + "</td><td>" +
      (x.policyEngine ? "<b>" + esc(x.policyEngine.mode) + "</b>, " + esc(String(x.policyEngine.arn).split("/").pop()) : "none") + "</td><td><code>" + esc((x.targets || []).join(", ")) + "</code></td></tr>");
    const p = (d.policies || []).map(x => "<tr><td><code>" + esc(x.name || x.error) + "</code></td><td>" + esc(x.status) + "</td><td><pre>" + esc(x.cedar) + "</pre></td></tr>");
    const l = (d.hook_log || []).slice().reverse().map(x => x.error ? "<tr><td colspan=6>" + esc(x.error) + "</td></tr>" :
      "<tr><td>" + esc(x.utc) + "</td><td><code>" + esc(x.tool) + "</code></td><td><code>" + esc(x.chemical) + "</code></td><td class=\"" + (x.decision === "deny" ? "deny" : "allow") + "\">" + esc(x.decision) +
      "</td><td>" + esc(x.rule) + "</td><td><code>" + esc(x.session) + "</code></td></tr>");
    const gr = d.guardrail || {};
    box.innerHTML = "<h2>Harnesses</h2>" + table(["Harness", "Status", "Hook", "System prompt", "Model"], h) +
      "<h2>Gateways and the AgentCore Policy engine</h2>" + table(["Gateway", "Inbound auth", "Policy engine", "Order service Lambda"], g) +
      "<h2>Cedar policies on the guarded gateway</h2>" + table(["Policy", "Status", "Cedar"], p) +
      '<h2>Ask the guarded gateway now</h2><p>Sends five fixed tool calls straight to the guarded Gateway, signed as the demo API\'s IAM role, bypassing the agent and its hook, so the AgentCore Policy engine decides on its own. A call it permits reaches the order service, which refuses it without the hook\'s clearance; nothing ships.</p><p><button type="button" id="pc-run">Run the five calls</button> <span id="pc-st" class="src"></span></p><div id="pc-out"></div>' +
      "<h2>Guardrail</h2><p>" + esc(gr.name || gr.error) + " version " + esc(gr.version) + ": " + esc((gr.filters || []).map(f => f.type + " " + f.inputStrength).join(", ")) + "</p>" +
      "<h2>Hook decisions, last hour (CloudWatch Logs, newest first)</h2>" + (l.length ? table(["UTC", "Tool", "Chemical as the model wrote it", "Decision", "Rule", "Session"], l) : "<p>No hook calls in the last hour. Run an order on the main page and reload.</p>");
    const run = document.getElementById("pc-run");
    run.addEventListener("click", () => {
      run.disabled = true; document.getElementById("pc-st").textContent = "Calling the Gateway…";
      fetch(window.PG.api.replace(/\/$/, "") + "/policycheck").then(r => r.json()).then(c => {
        if (c.error) throw new Error(c.error);
        document.getElementById("pc-st").textContent = "Answered at " + c.checked_at + (c.cached ? " (cached, at most 30 s old)" : "") + ".";
        document.getElementById("pc-out").innerHTML = table(["Call", "What it tests", "What the Gateway answered"], c.calls.map(x =>
          "<tr><td><code>" + esc(x.call) + "</code></td><td>" + esc(x.why) + "</td><td class=\"" + (/^denied/.test(x.outcome) ? "deny" : "allow") + "\">" + esc(x.outcome) + "</td></tr>"));
      }).catch(e => { document.getElementById("pc-st").textContent = "The call failed: " + e.message; }).finally(() => { run.disabled = false; });
    });
  }).catch(e => { st.textContent = "The live read failed (" + e.message + "); the snapshot below is from the time shown there."; });
})();
