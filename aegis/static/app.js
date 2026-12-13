const $ = (s) => document.querySelector(s);
const esc = (value) =>
  String(value)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const short = (id) => id.slice(0, 7);
const labels = ["Ticket", "Order", "Policy", "Refund", "Database", "Update"];
const names = [
  "Read support ticket",
  "Look up order",
  "Evaluate refund",
  "Issue refund",
  "Check database",
  "Update order",
];
const statuses = {
  ok: "Completed",
  failed: "Failed",
  blocked: "Blocked",
  running: "Running",
};
const origins = {
  executed: "Executed",
  cached: "Cached",
  reconciled: "Reconciled",
  receipt: "Receipt",
};
const paths = [
  "M4 4h16v16H4z M8 9h8 M8 14h5",
  "M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10",
  "M12 2Q12 12 22 12Q12 12 12 22Q12 12 2 12Q12 12 12 2Z",
  "M4 10a8 8 0 1 1 1 7 M4 4v6h6 M12 8v4l3 2",
  "M4 5a8 3 0 1 0 16 0a8 3 0 1 0-16 0 M4 5v14a8 3 0 0 0 16 0V5 M4 12a8 3 0 0 0 16 0",
  "M4 12l6 6 10-12",
  "M12 3v12 m-5-5 5 5 5-5 M4 16v5h16v-5",
  "M5 3v18 M5 14 Q18 14 18 4 M14 8l4-4 4 4",
  "M4 4v6h6 M4 10a8 8 0 1 1 1 7",
];
const icon = (i) =>
  `<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[i]}"/></svg>`;
let run,
  runs,
  selected,
  loading = false;
async function api(route = "", data) {
  const response = await fetch(
    "/api/runs" + route,
    data
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(data),
        }
      : {},
  );
  const json = await response.json();
  if (!response.ok) throw Error(json.detail || "Request failed");
  return json;
}
async function busy(fn) {
  if (loading) return;
  loading = true;
  $("#alert").hidden = true;
  try {
    await fn();
  } catch (e) {
    $("#alert").textContent = e.message;
    $("#alert").hidden = false;
  } finally {
    loading = false;
  }
}
async function load(id) {
  runs = await api();
  if (!runs.length) {
    $("#main").innerHTML =
      '<h1>Refund agent</h1><p>Start a sandbox run to inspect a refund workflow.</p><br><button class="primary" id="start">Run failure demo</button>';
    $("#start").onclick = () =>
      busy(async () => load((await api("", { fault: "database" })).id));
    return;
  }
  run = await api("/" + (id || runs[0].id));
  selected =
    run.status === "ok"
      ? Math.min(run.checkpoint, run.steps.length - 1)
      : run.steps.length - 1;
  if (selected < 0) selected = 0;
  draw();
}
function draw() {
  const { steps, ledger, config, status, id, parent } = run;
  const step = steps[selected];
  const checkpoint = steps.findIndex((s) => s.status !== "ok");
  const before = checkpoint < 0 ? steps.length : checkpoint;
  const denied = steps[2]?.output?.approved === false;
  $("#count").textContent = runs.length;
  $("#history").innerHTML = runs
    .map(
      (r) =>
        `<button class="run ${r.id === id ? "active" : ""}" data-id="${r.id}"><span class="row"><i class="${r.status}"></i>${r.parent ? "Fork" : "Run"} #${short(r.id)}<time>${new Date(r.started).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })}</time></span><small>${statuses[r.status]} ${r.parent ? " · ↳ " + short(r.parent) : ""}</small></button>`,
    )
    .join("");
  $("#main").innerHTML = `
 <div class="row top"><div><div class="cluster"><h1>Refund agent</h1><span class="tag ${status}"><i></i>${statuses[status]}</span></div>
 <div class="sub">#${short(id)} · ${esc(config.order)} ${parent ? `· from <button class="link" data-id="${parent}">#${short(parent)}</button>` : ""}</div></div>
 <div class="tools">
 <a href="/api/runs/${id}/test" download>${icon(6)} Export test</a>
 <button id="fork">${icon(7)} Fork run</button>
 <button class="primary" id="resume">${icon(8)} ${status === "ok" ? "Replay run" : "Resume run"}</button>
 </div></div>
 <section class="card flow">
 <div class="row"><h2>Execution path</h2><span class="cap">${denied ? "Refund declined" : before + " / 6 complete"}</span></div>
 <div class="graph">${labels.map((label, i) => `<div class="stage ${steps[i]?.status === "ok" ? "passed" : "stop"}"><button aria-label="${names[i]}" class="node ${steps[i]?.status || "pending"} ${selected === i ? "selected" : ""}" data-step="${i}" ${!steps[i] ? "disabled" : ""}>${icon(i)}</button>${label}</div>`).join("")}</div></section>
 <div class="panes">
 <section class="card">
 <div class="row heading"><h2>Trace timeline</h2><span class="cap">${steps.length} events</span></div>
 <div class="steps">${names
   .map((name, i) => {
     const s = steps[i];
     return `<button class="step ${selected === i ? "selected" : ""}" data-step="${i}" ${!s ? "disabled" : ""}>
 <span class="num">0${i + 1}</span><i class="${s?.status || "num"}"></i>${name}
 <span class="source ${s?.origin || ""}">${s ? origins[s.origin] || statuses[s.status] : denied ? "Skipped" : "Pending"}</span>
 <span class="ms">${s ? s.ms.toFixed(2) + " ms" : "—"}</span></button>`;
   })
   .join("")}</div>
 </section>
 <section class="card"><div class="row heading"><h2>Step inspector</h2><span class="cap">Step 0${selected + 1}</span></div>
 <div class="inside">${
   step
     ? `<div class="row"><strong>${esc(step.name)}</strong><span class="tag ${step.status}">${origins[step.origin] || statuses[step.status]}</span></div>
 <div class="eyebrow">Input · ${step.kind}</div><pre>${esc(JSON.stringify(step.inputs, null, 2))}</pre>
 ${step.error ? `<div class="eyebrow">Exception</div><div class="error">${esc(step.error)}</div>` : `<div class="eyebrow">Output</div><pre>${esc(JSON.stringify(step.output, null, 2))}</pre>`}
 ${step.key ? `<p>Action key</p><div class="code">${esc(step.key)}</div>` : ""}
 ${step.error ? `<p>${status === "blocked" ? "Resume to look up the receipt before continuing." : "Resume to retry this step with the fault cleared."}</p>` : ""}`
     : "Waiting for events…"
 }</div></section></div>
 <section class="card ledger"><div><h2>Sandbox ledger</h2><p>Current order state across all forks</p></div>
 <div class="metric"><span class="cap">Refunds</span><strong class="ok">${ledger.refunds} issued</strong></div>
 <div class="metric"><span class="cap">Total refunded</span><strong>$${((ledger.receipt?.amount_cents || 0) / 100).toFixed(2)}</strong></div>
 <div class="metric"><span class="cap">Order record</span><strong>${ledger.updated ? "Updated" : "Pending"}</strong></div></section>
 <details><summary>How replay works</summary><p>The local policy simulator approves orders up to ${config.window} days old. Resume reuses completed steps and clears the injected fault. Fork to recompute from a checkpoint. Writes use stable keys and verified receipts. Forks share the sandbox ledger, so a new decision cannot undo an earlier refund. No real payments or AI requests are made.</p></details>`;
  $("#resume").onclick = () =>
    replay(status === "ok" ? 0 : before, config.window);
  $("#fork").onclick = () => dialog(before);
}
function replay(checkpoint, window) {
  busy(async () =>
    load((await api("/" + run.id + "/fork", { checkpoint, window })).id),
  );
}
function dialog(before) {
  const fork = before !== undefined;
  $("#form").innerHTML = `<h2>${fork ? "Fork run" : "New sandbox run"}</h2>
 ${
   fork
     ? `<p>Reuse earlier results and recompute from the selected step. The original trace stays intact. Existing refunds remain settled.</p>
 <label for="point">Restart at</label>
 <select id="point">${names
   .slice(0, before + 1)
   .map(
     (n, i) =>
       `<option value="${i}" ${i === Math.min(before, selected) ? "selected" : ""}>0${i + 1} · ${n}</option>`,
   )
   .join("")}</select>
 <label for="days">Refund window in days</label>
 <input type="number" min="1" max="365" required id="days" value="${run.config.window}">
 <p>This order is 12 days old. Choose step 3 or earlier to change the policy.</p>`
     : `<p>Run the refund agent with a fresh synthetic order.</p><label for="fault">Failure scenario</label>
 <select id="fault"><option value="database">Database offline after refund</option><option value="receipt">Payment receipt lost</option><option value="none">No failure</option></select>`
 }
 <div class="tools"><button type="button" id="cancel">Cancel</button><button class="primary">${fork ? "Create fork" : "Start run"}</button></div>`;
  $("#cancel").onclick = () => $("#modal").close();
  if (fork) {
    $("#point").onchange = () => {
      $("#days").disabled = Number($("#point").value) > 2;
      if ($("#days").disabled) $("#days").value = run.config.window;
    };
    $("#point").onchange();
  }
  $("#form").onsubmit = (e) => {
    e.preventDefault();
    $("#modal").close();
    if (fork) replay(Number($("#point").value), Number($("#days").value));
    else
      busy(async () => load((await api("", { fault: $("#fault").value })).id));
  };
  $("#modal").showModal();
}
$("#new").onclick = () => dialog();
document.addEventListener("click", (e) => {
  const b = e.target.closest("button");
  if (b?.dataset.id) busy(() => load(b.dataset.id));
  if (b?.dataset.step) {
    selected = Number(b.dataset.step);
    draw();
  }
});
busy(() => load());
