/* SentinelTrace AI dashboard — all verdicts come from POST /investigate. */

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function loadPresets() {
  try {
    const res = await fetch("/presets");
    const presets = await res.json();
    $("presets").innerHTML = presets.map((p, i) =>
      `<button class="preset-btn" data-i="${i}">${esc(p.name)}</button>`).join("");
    window._presets = presets;
    document.querySelectorAll(".preset-btn").forEach(b =>
      b.onclick = () => { $("payload").value = JSON.stringify(window._presets[+b.dataset.i].payload, null, 2); });
    if (presets.length) $("payload").value = JSON.stringify(presets[0].payload, null, 2);
  } catch (e) {
    $("presets").innerHTML = `<em>presets unavailable: ${esc(e)}</em>`;
  }
}

async function checkHealth() {
  try {
    const h = await (await fetch("/health")).json();
    $("health").textContent = h.status === "ok" ? "● backend healthy" : "● degraded";
    $("health").style.color = h.status === "ok" ? "var(--green)" : "var(--red)";
  } catch { $("health").textContent = "● backend offline"; $("health").style.color = "var(--red)"; }
}

function badgeFor(verdict) {
  const v = verdict.toLowerCase();
  return v === "approve" ? "approve" : v === "block" ? "block" : "stepup";
}

function render(r) {
  $("empty").classList.add("hidden");
  $("report").classList.remove("hidden");

  const vb = $("verdictBadge");
  vb.textContent = r.verdict;
  vb.className = "badge " + badgeFor(r.verdict);
  $("tierBadge").textContent = "tier: " + r.risk_tier;
  $("dataBadge").textContent = "data: " + r.data_status;
  $("dataBadge").className = "badge data " + r.data_status.toLowerCase();
  $("overrideBanner").classList.toggle("hidden", !r.policy_override_applied);

  $("confFill").style.width = r.confidence_score + "%";
  $("confText").textContent = `confidence ${r.confidence_score}/100`;
  $("latency").textContent = `⏱ ${r.total_latency_ms} ms total`;
  $("llmMode").textContent = `mode: ${r.llm_mode}`;
  $("narrative").textContent = r.narrative;
  $("nextAction").textContent = "→ " + r.recommended_next_action;
  $("disputeNote").textContent = r.dispute_eligibility_note;

  // missing data flags
  if (r.missing_data_flags && r.missing_data_flags.length) {
    $("missingFlags").classList.remove("hidden");
    $("missingFlags").innerHTML = "<b>Missing data flags:</b> " +
      r.missing_data_flags.map(esc).join(" · ");
  } else $("missingFlags").classList.add("hidden");

  // conflicts
  if (r.conflict_resolution && r.conflict_resolution.length) {
    $("conflicts").classList.remove("hidden");
    $("conflicts").innerHTML = "<b>Conflict resolution:</b><ul style='margin:4px 0 0 18px'>" +
      r.conflict_resolution.map(c => `<li>${esc(c)}</li>`).join("") + "</ul>";
  } else $("conflicts").classList.add("hidden");

  // facts table
  $("factsTable").querySelector("tbody").innerHTML = r.facts_evidence.map(f =>
    `<tr><td>${esc(f.fact)}</td>` +
    `<td class="${f.data_status === "MISSING" ? "missing" : ""}">${esc(JSON.stringify(f.value))}` +
    (f.note ? `<br><small style="color:var(--muted)">${esc(f.note)}</small>` : "") + `</td>` +
    `<td><code>${esc(f.source)}</code>${f.source_id ? `<br><small>${esc(f.source_id)}</small>` : ""}</td></tr>`
  ).join("");

  // policies
  $("policyList").innerHTML = r.policy_evidence.map(p =>
    `<div class="policy ${p.authority.toLowerCase()}">` +
    `<span class="auth ${p.authority}">${p.authority}</span>` +
    `<span class="pid">${esc(p.policy_id)}</span> — ${esc(p.title)}` +
    `<div><span class="${p.matched ? "match-yes" : "match-no"}">● ${p.matched ? "MATCHED" : "not triggered"}</span>` +
    ` <small style="color:var(--muted)">${esc(p.citation)}</small></div>` +
    (p.rationale ? `<details><summary>rationale</summary><div style="margin-top:4px;color:var(--muted)">${esc(p.rationale)}</div></details>` : "") +
    `</div>`).join("");

  // audit trail
  $("auditTrail").innerHTML = r.audit_trace.map(s =>
    `<li class="${s.status.toLowerCase()}">` +
    `<span class="step-name">${esc(s.step)}${s.tool ? ` <small>(${esc(s.tool)})</small>` : ""}</span>` +
    `<span>${esc(s.status)}</span>` +
    `<span class="step-meta">${s.latency_ms}ms</span>` +
    `</li>`).join("");
}

async function run() {
  let payload;
  try { payload = JSON.parse($("payload").value); }
  catch (e) { alert("Invalid JSON: " + e.message); return; }
  payload.kyc_mode = $("kycMode").value;
  $("run").disabled = true; $("run").textContent = "Investigating…";
  try {
    const res = await fetch("/investigate", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!res.ok) { const t = await res.text(); throw new Error(t); }
    render(await res.json());
  } catch (e) {
    alert("Investigation failed: " + e.message);
  } finally {
    $("run").disabled = false; $("run").textContent = "▶ Run Investigation";
  }
}

$("run").onclick = run;
$("interviewMode").onchange = (e) =>
  $("interviewHints").classList.toggle("hidden", !e.target.checked);

loadPresets(); checkHealth();
