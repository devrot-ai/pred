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
  queued: "Queued",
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
  const response = await request(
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
    flush();
  }
}
async function load(id) {
  comparing = false;
  pinned = false;
  runs = await api();
  if (!runs.length && viewer) {
    $("#main").innerHTML =
      "<h1>No recorded runs</h1><p>Waiting for an editor or SDK workflow to create a trace.</p>";
    return;
  }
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
let follow = true,
  comparing = false,
  pinned = false;
const json = (data) => esc(JSON.stringify(data, null, 2));
const mark = (state) =>
  `<span class="tag ${state}"><i></i>${statuses[state]}</span>`;
const number = (i) => String(i + 1).padStart(2, "0");
const pendingRun = (r) => ["queued", "running"].includes(r.status);
function jobInfo() {
  if (!run.job) return "";
  if (run.status === "queued")
    return '<div class="job">Waiting for a worker · This trace will update automatically.</div>';
  return `<div class="job"><span>Worker <strong>${esc(run.job.worker)}</strong></span><span>Attempt ${run.job.attempts}</span></div>`;
}
function candidates() {
  return runs.filter(
    (r) => r.workflow === run.workflow && r.id !== run.id && !pendingRun(r),
  );
}
function compareButton() {
  return !pendingRun(run) && candidates().length
    ? '<button id="compare">⇄ Compare</button>'
    : "";
}
function summaryCard(info, label) {
  return `<section class="card summary">
 <div class="row"><div class="cluster"><span class="cap">${label}</span><button class="link code" data-id="${info.id}">#${short(info.id)}</button></div>${mark(info.status)}</div>
 <div class="stats">
 ${[
   ["Step time", info.step_ms.toFixed(2) + " ms"],
   ["Model calls", info.models],
   ["Cached", info.cached],
   ["Tokens", info.tokens ?? "—"],
 ]
   .map(
     ([k, v]) =>
       `<div><span class="cap">${k}</span><strong>${v}</strong></div>`,
   )
   .join("")}
 </div>${info.pricing_enabled ? `<div class="estimate"><span>Estimated model cost</span><strong>${info.estimated_usd === null ? "Unavailable" : "$" + esc(info.estimated_usd)}</strong></div>` : ""}${info.error ? `<div class="error">${esc(info.error)}</div>` : ""}</section>`;
}
function drawHistory() {
  $("#count").textContent = runs.length;
  $("#history").innerHTML = runs
    .map(
      (r) =>
        `<button class="run ${r.id === run.id ? "active" : ""}" data-id="${r.id}"><span class="row"><i class="${r.status}"></i><span class="clip">${esc(r.workflow)}</span><time>${new Date(r.started).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })}</time></span><small>#${short(r.id)} · ${statuses[r.status]}</small></button>`,
    )
    .join("");
  $("#follow").checked = follow;
}
function drawCustom() {
  const { steps, status, parent, id, config, workflow } = run;
  const s = steps[selected];
  $("#main").innerHTML =
    `<div class="row top"><div><div class="cluster"><h1>${esc(workflow)}</h1>${mark(status)}</div>
 <div class="sub">${run.job ? "Background job" : "Python SDK"} · #${short(id)} ${parent ? `· from <button class="link" data-id="${parent}">#${short(parent)}</button>` : ""}</div></div>
 <div class="tools"><button id="branches">${icon(7)} Branches</button>${compareButton()}<a href="/api/runs/${id}" download="trace-${short(id)}.json">${icon(6)} Trace JSON</a></div></div>
 ${jobInfo()}${summaryCard(run.summary, "Execution")}
 <div class="panes"><section class="card">
 <div class="row heading"><h2>Trace timeline</h2><span class="cap">${steps.length} steps</span></div>
 <div class="steps">${
   steps
     .map(
       (
         e,
         i,
       ) => `<button class="step ${selected === i ? "selected" : ""}" data-step="${i}">
 <span class="num">${number(i)}</span><i class="${e.status}"></i><span class="stepname">${esc(e.name)}</span>
 <span class="source ${e.origin || ""}">${origins[e.origin] || statuses[e.status]}</span>
 <span class="ms">${e.status === "running" ? "…" : e.ms.toFixed(2) + " ms"}</span></button>`,
     )
     .join("") || "<p>No steps recorded yet.</p>"
 }</div></section>
 <section class="card"><div class="row heading"><h2>Step inspector</h2><span class="cap">${s ? "Step " + number(selected) : ""}</span></div>
 <div class="inside">${
   s
     ? `<div class="row"><strong>${esc(s.name)}</strong>${mark(s.status)}</div><div class="eyebrow">Input · ${s.kind}</div><pre>${json(s.inputs)}</pre>
 ${s.key ? `<div class="eyebrow">Action key</div><pre>${esc(s.key)}</pre>` : ""}
 ${s.error ? `<div class="error">${esc(s.error)}</div>` : `<div class="eyebrow">${s.status === "running" ? "Live output" : "Output"}</div><pre>${s.status === "running" ? esc(s.partial || "Waiting for response…") : json(s.output)}</pre>`}`
     : "Select a recorded step."
 }</div></section></div>
 <details><summary>Run configuration</summary><pre>${json(config)}</pre></details>
 <details ${pendingRun(run) ? "hidden" : ""}><summary>Replay from Python</summary><p>Use your original recorder and workflow function. For an async workflow, replace <code>store.run</code> with <code>await store.arun</code>. Set checkpoint to the number of successful steps to reuse. Steps after it execute again, including model calls.</p><pre>previous = store.read("${id}")
store.run(previous["workflow"], agent, previous["config"],
          parent=previous["id"], checkpoint=${Math.max(0, Math.min(selected, steps.findIndex((e) => e.status !== "ok") < 0 ? steps.length : steps.findIndex((e) => e.status !== "ok")))})</pre></details>`;
}
function diffCell(step, changes) {
  if (!step) return '<div class="missing">No matching step</div>';
  return `<div class="cell">
 <div class="row"><span class="${step.status}">${origins[step.origin] || statuses[step.status]}</span><span class="num">${step.ms.toFixed(2)} ms</span></div>
 <details ${changes.includes("inputs") ? "open" : ""}><summary>Inputs</summary><pre>${json(step.inputs)}</pre></details>
 ${step.key ? `<p>Action key · ${esc(step.key)}</p>` : ""}
 <div class="eyebrow">${step.error ? "Exception" : "Output"}</div><pre class="${step.error ? "error" : ""}">${step.error ? esc(step.error) : json(step.output)}</pre></div>`;
}
async function showComparison(baseline) {
  const choices = candidates();
  const base =
    baseline || choices.find((r) => r.id === run.parent)?.id || choices[0].id;
  const result = await api("/" + run.id + "/compare/" + base);
  comparing = true;
  follow = false;
  drawHistory();
  const outcomeChanged = (row) =>
    row.changes.some((c) =>
      ["status", "output", "error", "added", "removed"].includes(c),
    );
  const changed = result.rows.filter(outcomeChanged).length;
  $("#main").innerHTML =
    `<div class="row top"><div><h1>Compare runs</h1><div class="sub">${esc(run.workflow)} · ${changed} of ${result.rows.length} step outcomes changed</div></div>
 <div class="tools"><select id="baseline" aria-label="Select baseline">${choices.map((r) => `<option value="${r.id}" ${r.id === base ? "selected" : ""}>Baseline #${short(r.id)} · ${statuses[r.status]}</option>`).join("")}</select>
 <button id="close-diff">Back to trace</button></div></div>
 <div class="diffgrid">${summaryCard(result.base, "Baseline")}${summaryCard(result.current, "Current")}</div>
 <div class="row diffhead"><h2>Step differences</h2><label class="switch"><input id="only" type="checkbox"> Changed outcomes only</label></div>
 <div id="diffrows"><p id="identical">No step outcomes changed.</p>${result.rows.map((row, i) => `<section class="card diffrow ${outcomeChanged(row) ? "" : "unchanged"}"><div class="row heading"><h2><span class="num">${number(i)} </span> ${esc(row.name)}</h2><div class="chips">${row.changes.map((c) => `<span>${esc(c)}</span>`).join("") || "Unchanged"}</div></div><div class="diffgrid">${diffCell(row.left, row.changes)}${diffCell(row.right, row.changes)}</div></section>`).join("")}</div>
 <p>Aligned by step name, kind and occurrence. Step time sums recorded durations. Token counts exclude cached responses. A dash means usage was unavailable.</p>`;
  $("#baseline").onchange = (e) => busy(() => showComparison(e.target.value));
  $("#close-diff").onclick = () => {
    comparing = false;
    draw();
  };
  $("#only").onchange = (e) =>
    $("#diffrows").classList.toggle("changed-only", e.target.checked);
}
function draw() {
  drawHistory();
  if (run.ledger && !pendingRun(run)) drawSandbox();
  else drawCustom();
  $("#branches").onclick = branches;
  if (viewer) {
    $("#resume")?.remove();
    $("#fork")?.remove();
  }
  if ($("#compare")) $("#compare").onclick = () => busy(() => showComparison());
}

function drawSandbox() {
  const { steps, ledger, config, status, id, parent } = run;
  const step = steps[selected];
  const checkpoint = steps.findIndex((s) => s.status !== "ok");
  const before = checkpoint < 0 ? steps.length : checkpoint;
  const denied = steps[2]?.output?.approved === false;
  $("#main").innerHTML = `
 <div class="row top"><div><div class="cluster"><h1>Refund agent</h1><span class="tag ${status}"><i></i>${statuses[status]}</span></div>
 <div class="sub">#${short(id)} · ${esc(config.order)} ${parent ? `· from <button class="link" data-id="${parent}">#${short(parent)}</button>` : ""}</div></div>
 <div class="tools">
 <button id="branches">${icon(7)} Branches</button>${compareButton()}<a href="/api/runs/${id}/test" download>${icon(6)} Export test</a>
 <button id="fork">${icon(7)} Fork run</button>
 <button class="primary" id="resume">${icon(8)} ${status === "ok" ? "Replay run" : "Resume run"}</button>
 </div></div>
 ${jobInfo()} <section class="card flow">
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
  if (b?.dataset.id) {
    follow = false;
    busy(() => load(b.dataset.id));
  }
  if (b?.dataset.step) {
    pinned = true;
    selected = Number(b.dataset.step);
    draw();
  }
});
let pending = false;
let refreshing = false;
async function refresh() {
  if (refreshing) {
    pending = true;
    return;
  }
  refreshing = true;
  try {
    await updateTrace();
  } finally {
    refreshing = false;
    flush();
  }
}
async function updateTrace() {
  if (loading || $("#modal").open || $("#tree").open) {
    pending = true;
    return;
  }
  pending = false;
  try {
    const history = await api();
    if (loading || $("#modal").open || $("#tree").open) {
      pending = true;
      return;
    }
    if (!history.length) return;
    if (!run || (follow && history[0].id !== run.id)) {
      await busy(() => load(history[0].id));
      return;
    }
    runs = history;
    drawHistory();
    if (comparing || (!pendingRun(run) && !run.ledger)) return;
    const previous = run;
    const fresh = await api("/" + run.id);
    if (
      run !== previous ||
      loading ||
      comparing ||
      $("#modal").open ||
      $("#tree").open
    ) {
      pending = true;
      return;
    }
    if (JSON.stringify(fresh) === JSON.stringify(run)) return;
    run = fresh;
    if (!pinned) selected = Math.max(0, run.steps.length - 1);
    draw();
  } catch {
    $("#stream").textContent = "Refresh failed";
  }
}
function flush() {
  if (
    pending &&
    !refreshing &&
    !loading &&
    !($("#modal").open || $("#tree").open)
  )
    refresh();
}
$("#modal").addEventListener("close", flush);
$("#follow").onchange = (e) => {
  follow = e.target.checked;
  if (follow) {
    comparing = false;
    busy(() => load());
  }
};
// Place leaf runs in separate lanes and center each parent above its descendants.
function family(current) {
  const byId = new Map(
    runs.map((item) => [item.id, { ...item, children: [] }]),
  );
  for (const node of byId.values())
    byId.get(node.parent)?.children.unshift(node);
  let root = byId.get(current);
  while (byId.has(root.parent)) root = byId.get(root.parent);
  const layout = [root];
  root.level = 0;
  for (const node of layout) {
    for (const child of node.children) {
      child.level = node.level + 1;
      layout.push(child);
    }
  }
  let lane = 0;
  const stack = [root];
  while (stack.length) {
    const node = stack.pop();
    if (node.children.length) stack.push(...node.children.slice().reverse());
    else node.lane = lane++;
  }
  for (let i = layout.length - 1; i >= 0; i--) {
    const n = layout[i];
    if (n.children.length)
      n.lane = (n.children[0].lane + n.children.at(-1).lane) / 2;
    n.x = 22 + n.level * 235;
    n.y = 22 + n.lane * 113;
  }
  return {
    layout,
    byId,
    width: Math.max(...layout.map((n) => n.x)) + 202,
    height: lane * 113 + 18,
  };
}
function branches() {
  const modal = $("#tree");
  const { layout, byId, width, height } = family(run.id);
  const path = new Set();
  for (let n = byId.get(run.id); n; n = byId.get(n.parent)) path.add(n.id);
  $("#tree-count").textContent =
    run.workflow +
    " · " +
    layout.length +
    (layout.length === 1 ? " run" : " runs");
  const map = $("#map");
  map.innerHTML = `<div class="canvas" style="width:${width}px;height:${height}px"><svg aria-hidden="true" width="${width}" height="${height}">${layout
    .slice(1)
    .map((n) => {
      const parent = byId.get(n.parent),
        x = parent.x + 180,
        y = parent.y + 42;
      return `<path class="${path.has(n.id) ? "ancestry" : ""}" d="M${x},${y} C${x + 32},${y} ${n.x - 32},${n.y + 42} ${n.x},${n.y + 42}"/>`;
    })
    .join("")}</svg>
 ${layout
   .map(
     (
       n,
     ) => `<button class="branch-node" style="top:${n.y}px;left:${n.x}px" data-node="${n.id}" aria-pressed="false">
 <span class="row"><span class="code">#${short(n.id)}</span><span class="cap">${n.id === run.id ? "Current" : n.parent ? "Fork" : "Root"}</span></span>
 <span class="row"><span class="${n.status}"><i></i> ${statuses[n.status]}</span><span class="num">${n.parent ? n.checkpoint + " reused" : "Original"}</span></span></button>`,
   )
   .join("")}</div>`;
  const details = $("#node-info");
  let picked;
  async function pick(id) {
    picked = id;
    for (const button of map.querySelectorAll("button"))
      button.setAttribute("aria-pressed", String(button.dataset.node === id));
    details.textContent = "Loading trace…";
    try {
      const selectedRun = await api("/" + id);
      if (id !== picked || !modal.open) return;
      const { steps, status, parent, checkpoint, config } = selectedRun;
      const decision = selectedRun.ledger && steps[2]?.output?.approved;
      const isCurrent = id === run.id;
      const comparable =
        !isCurrent && !pendingRun(run) && !pendingRun(selectedRun);
      details.innerHTML = `<div class="row"><h2>#${short(id)}</h2>${mark(status)}</div>
     <div class="sub">${esc(new Date(selectedRun.started).toLocaleString())}</div>
     <div class="branch-meta"><div><span class="cap">Parent</span>${parent ? `<button id="parent-node" class="link">#${short(parent)}</button>` : "Original run"}</div>
     <div><span class="cap">Checkpoint</span>${checkpoint ? checkpoint + " steps reused" : "Run from start"}</div>
     <div><span class="cap">Events</span>${steps.length}</div>
     ${selectedRun.ledger ? `<div><span class="cap">Refund window</span>${esc(config.window)} days</div>` : ""}</div>
     ${typeof decision === "boolean" ? `<p>Policy decision · <strong>${decision ? "Approved" : "Declined"}</strong></p>` : ""}
     ${selectedRun.error ? `<div class="error">${esc(selectedRun.error)}</div>` : ""}
     <div class="branch-actions"><button class="primary full" id="view-node">${isCurrent ? "Back to trace" : "Open trace"}</button>
     ${comparable ? `<button class="full" id="diff-node">Compare with #${short(run.id)}</button>` : ""}</div>`;
      $("#view-node").onclick = () => {
        modal.close();
        if (!isCurrent) busy(() => load(id));
      };
      if ($("#diff-node"))
        $("#diff-node").onclick = () => {
          modal.close();
          busy(() => showComparison(id));
        };
      if ($("#parent-node"))
        $("#parent-node").onclick = () => focusNode(parent);
    } catch {
      if (picked === id) details.textContent = "Could not load trace.";
    }
  }
  function focusNode(id) {
    const node = byId.get(id);
    map.scrollTo({
      top: node.y + 42 - map.clientHeight / 2,
      left: node.x + 90 - map.clientWidth / 2,
    });
    pick(id);
  }
  map.onclick = (e) => {
    const target = e.target.closest("[data-node]");
    if (target) pick(target.dataset.node);
  };
  follow = false;
  drawHistory();
  modal.showModal();
  focusNode(run.id);
}
$("#tree-close").onclick = () => $("#tree").close();
$("#tree").addEventListener("close", flush);

// A protected tab keeps its key in memory. No key is placed in a URL or storage.
let accessKey = "",
  viewer = false;
async function request(path, options = {}) {
  const headers = new Headers(options.headers);
  if (accessKey) headers.set("Authorization", "Bearer " + accessKey);
  const response = await fetch(path, {
    ...options,
    headers,
    cache: "no-store",
    redirect: "error",
  });
  if (response.status === 401 && !$("#entry").open) location.reload();
  return response;
}
async function connectWorkspace(key) {
  const headers = key ? { Authorization: "Bearer " + key } : {};
  const response = await fetch("/api/session", {
    headers,
    cache: "no-store",
    redirect: "error",
  });
  if (response.status === 401) {
    $("#stream").textContent = "Locked";
    if (!$("#entry").open) $("#entry").showModal();
    $("#login-error").textContent = key
      ? "That access key was not recognized."
      : "";
    $("#access-key").focus();
    return;
  }
  if (!response.ok) throw Error("Could not open workspace");
  const session = await response.json();
  accessKey = key;
  viewer = session.role === "viewer";
  $("#entry").close();
  $("#workspace").textContent = session.name;
  $("#lock").hidden = !session.protected;
  $("#lock").textContent = viewer ? "Viewer · Lock" : "Editor · Lock";
  $("#new").hidden = viewer;
  $(".layout").hidden = false;
  await busy(() => load());
  listen();
}
$("#entry").oncancel = (e) => e.preventDefault();
$("#unlock").onsubmit = async (e) => {
  e.preventDefault();
  const key = $("#access-key").value.trim();
  $("#access-key").value = "";
  $("#unlock button").disabled = true;
  try {
    await connectWorkspace(key);
  } catch {
    $("#login-error").textContent = "Could not connect. Try again.";
  } finally {
    $("#unlock button").disabled = false;
  }
};
$("#lock").onclick = () => location.reload();
window.addEventListener("pageshow", (e) => {
  if (e.persisted && accessKey) location.reload();
});

async function listen() {
  for (;;) {
    try {
      const response = await request("/api/live");
      if (!response.ok) throw Error("Stream unavailable");
      $("#stream").textContent = "Live";
      const reader = response.body
        .pipeThrough(new TextDecoderStream())
        .getReader();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += value;
        const frames = buffer.split("\n\n");
        buffer = frames.pop();
        if (frames.some((frame) => frame.includes("data: refresh"))) refresh();
      }
    } catch {
      /* reconnect after a service restart */
    }
    $("#stream").textContent = "Reconnecting";
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
}
document.addEventListener("click", (e) => {
  const link = e.target.closest("a[download]");
  if (!link || !accessKey) return;
  e.preventDefault();
  busy(async () => {
    const response = await request(link.pathname);
    if (!response.ok) throw Error("Export unavailable");
    const url = URL.createObjectURL(await response.blob());
    const save = document.createElement("a");
    save.href = url;
    save.download = link.download || "test_refund_" + short(run.id) + ".py";
    save.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  });
});
connectWorkspace("").catch((e) => {
  $("#alert").hidden = false;
  $("#alert").textContent = e.message;
});
