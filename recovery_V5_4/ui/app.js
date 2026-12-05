"use strict";
const $ = (id) => document.getElementById(id);
let me = null, source = null;
let scanned = [];                 // clips the server found in the media folders
const basket = [];                // clips added by drop, paste or the file chooser: { path, name, keep }
const checked = new Set();        // paths ticked for the automatic cut
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const stem = (n) => n.replace(/\.[^.]+$/, "");
let rv = null;   // the sync review being looked at: { jobId, clip, sound, data, lagMs, focus, span, seq }

async function api(method, path, body) {
  const opt = { method, credentials: "same-origin", headers: {} };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  let data = {};
  try { data = await r.json(); } catch (e) { /* no body */ }
  if (!r.ok) { const err = new Error(data.error || ("Error " + r.status)); err.status = r.status; throw err; }
  return data;
}

function cell(tr, text, cls) { const td = document.createElement("td"); td.textContent = text == null ? "" : String(text); if (cls) td.className = cls; tr.appendChild(td); return td; }

const localServer = ["127.0.0.1", "localhost", "[::1]"].includes(location.hostname);   // Final Cut Pro opens on the server's own Mac
const watchedJobs = new Set(), openedJobs = new Set();       // jobs seen working in this page, so an old finished one is not reopened
async function openInFcp(name, loud) {
  try { await api("POST", "/api/timelines/" + encodeURIComponent(name) + "/open", {}); if (loud) $("jobMsg").textContent = "Opening " + name + " in Final Cut Pro."; }
  catch (e) { if (loud) $("jobMsg").textContent = e.message; }
}

function renderJobs(jobs) {
  const tb = $("jobs"); tb.replaceChildren();
  $("tally").classList.toggle("busy", jobs.some((j) => j.state === "queued" || j.state === "running"));
  $("tally").title = $("tally").classList.contains("busy") ? "working" : "idle";
  for (const j of jobs) {
    if (!j.timeline && j.kind === "timeline" && (j.state === "queued" || j.state === "running")) watchedJobs.add(j.id);
    const tr = document.createElement("tr");
    cell(tr, j.id); cell(tr, j.name || j.kind); cell(tr, j.user);
    cell(tr, j.state === "waiting" ? "waiting to deliver" : j.state, "state-" + j.state);
    cell(tr, j.progress);
    if (j.timeline && j.state === "done") {
      const t = document.createElement("td"), a = document.createElement("a");
      a.href = "/api/timelines/" + encodeURIComponent(j.timeline); a.textContent = "Download timeline"; a.setAttribute("download", j.timeline);
      t.appendChild(a);
      if (localServer) {
        const o = document.createElement("button"); o.type = "button"; o.className = "secondary"; o.textContent = "Open in Final Cut Pro";
        o.addEventListener("click", () => openInFcp(j.timeline, true)); t.appendChild(o);
        if (watchedJobs.has(j.id) && !openedJobs.has(j.id)) { openedJobs.add(j.id); openInFcp(j.timeline, false); }   // as V3: the timeline opens by itself
      }
      tr.appendChild(t);
    } else { cell(tr, j.error || j.message); }
    const td = document.createElement("td");
    if (j.state === "queued" || j.state === "running") {
      const b = document.createElement("button"); b.type = "button"; b.className = "secondary"; b.textContent = "Cancel";
      b.addEventListener("click", async () => { try { await api("POST", "/api/jobs/" + j.id + "/cancel", {}); } catch (e) { $("jobMsg").textContent = e.message; } });
      td.appendChild(b);
    }
    tr.appendChild(td); tb.appendChild(tr);
  }
}

function live() {
  if (source) source.close();
  source = new EventSource("/api/stream");
  source.addEventListener("jobs", (e) => { $("live").textContent = ""; renderJobs(JSON.parse(e.data)); });
  source.addEventListener("signedout", () => { source.close(); show(null); });
  source.onerror = () => { $("live").textContent = "Live updates interrupted, reconnecting..."; };
}

const allClips = () => { const seen = new Set(), out = []; for (const c of [...basket, ...scanned]) if (!seen.has(c.path)) { seen.add(c.path); out.push(c); } return out; };

async function loadClips() {
  scanned = (await api("GET", "/api/clips")).clips;
  refillLists();
}

function refillLists() {
  const sel = $("clip"), snd = $("sound"), keepClip = sel.value, keepSound = snd.value;
  sel.replaceChildren(); snd.replaceChildren();
  const none = document.createElement("option"); none.value = ""; none.textContent = "Use the picture's own sound"; snd.appendChild(none);
  const clips = allClips();
  for (const c of clips) {
    for (const target of [sel, snd]) { const o = document.createElement("option"); o.value = c.path; o.textContent = c.name; target.appendChild(o); }
  }
  if (clips.some((c) => c.path === keepClip)) sel.value = keepClip;
  if (clips.some((c) => c.path === keepSound)) snd.value = keepSound;
  fillAuto(clips); updateSyncUi();
}

/* ---- automatic cut ---- */
function fillAuto(clips) {
  const list = $("aclipList"), rec = $("arec");
  list.replaceChildren(); rec.replaceChildren();
  const none = document.createElement("option"); none.value = ""; none.textContent = "Use the first camera's sound"; rec.appendChild(none);
  for (const c of clips) {
    const row = document.createElement("label"); row.className = "inline";
    const box = document.createElement("input"); box.type = "checkbox"; box.value = c.path; box.dataset.name = c.name;
    box.checked = checked.has(c.path);
    box.addEventListener("change", () => { box.checked ? checked.add(c.path) : checked.delete(c.path); autoChanged(); });
    row.append(box, " " + c.name); list.appendChild(row);
    const o = document.createElement("option"); o.value = c.path; o.textContent = c.name; rec.appendChild(o);
  }
  autoChanged();
}
const chosenClips = () => [...document.querySelectorAll("#aclipList input:checked")];
function autoChanged() {
  const mode = $("amode").value, iv = mode === "interview", chosen = chosenClips();
  $("aiv").hidden = !iv;
  $("adurRow").hidden = mode === "block"; $("abufRow").hidden = iv || mode === "block";
  $("aqualRow").hidden = mode !== "auto"; $("aprotRow").hidden = iv || mode === "block";
  $("adestRow").hidden = !(me && me.xdcam);
  const w = $("awide"), keep = w.value; w.replaceChildren();
  chosen.forEach((b, i) => { const o = document.createElement("option"); o.value = String(i); o.textContent = (i + 1) + ": " + b.dataset.name; w.appendChild(o); });
  if (keep && Number(keep) < chosen.length) w.value = keep;
}
$("amode").addEventListener("change", autoChanged);
function autoBody() {
  const mode = $("amode").value, body = { mode, clips: chosenClips().map((b) => b.value), name: $("aname").value };
  if (!$("adestRow").hidden) body.destination = $("adest").value;
  if (mode !== "block" && $("adur").value.trim()) body.dur = $("adur").value.trim();
  if (mode === "interview") {
    body.wide = Number($("awide").value || 0); body.pattern = $("apat").value; body.insync = $("ainsync").checked;
    body.accept_sync = $("aaccept").checked; body.words = $("awords").checked; if ($("arec").value) body.recorder = $("arec").value;
    const we = Number($("awideevery").value || 0); if (we > 0) { body.wide_every = we; body.wide_len = Number($("awidelen").value || 4); }
  } else {
    body.buffer = $("abuf").checked; body.quality = $("aqual").value;
    body.protect = [$("aprot").value, ...keepLines()].filter((x) => x.trim()).join("\n");
  }
  return body;
}

/* per-clip "keep 10-25" boxes in the media list (V3), turned into the protected-parts lines the server reads */
function normKeep(text) {
  return text.split(",").map((p) => p.trim()).filter(Boolean).map((p) => {
    const m = p.match(/^(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)$/);
    return m ? m[1] + "s-" + m[2] + "s" : p;
  }).join(", ");
}
function keepLines() {
  const lines = [];
  for (const b of basket) if (b.keep && b.keep.trim() && checked.has(b.path)) lines.push(stem(b.name) + " = " + normKeep(b.keep));
  return lines;
}

/* ---- mode tiles (V3's four cut modes) ---- */
for (const t of document.querySelectorAll("#modeTiles .tile")) {
  t.addEventListener("click", () => {
    $("amode").value = t.dataset.mode;
    for (const o of document.querySelectorAll("#modeTiles .tile")) o.classList.toggle("on", o === t);
    autoChanged();
  });
}

/* ---- media basket: drop, paste, file chooser ---- */
function bmsg(text, cls) { const m = $("bMsg"); m.textContent = text || ""; m.className = "msg" + (cls ? " " + cls : ""); }
function addToBasket(path, name) {
  if (basket.some((b) => b.path === path)) { bmsg("Already added: " + name); return false; }
  basket.push({ path, name: name || path.split("/").pop(), keep: "" }); checked.add(path);
  renderBasket(); refillLists(); return true;
}
function renderBasket() {
  const box = $("bList"); box.replaceChildren();
  basket.forEach((b, i) => {
    const row = document.createElement("div"); row.className = "bclip";
    const label = document.createElement("span"); label.textContent = "CAM " + (i + 1) + " \u00b7 " + b.name; label.title = b.path;
    const small = document.createElement("small"); small.textContent = b.path.split("/").slice(-4, -1).join(" / "); label.appendChild(small);
    const right = document.createElement("span"); right.className = "row";
    const keep = document.createElement("input"); keep.className = "keepin"; keep.placeholder = "keep 10-25"; keep.value = b.keep; keep.title = "protect this part of the clip (seconds or timecode)";
    keep.addEventListener("change", () => { b.keep = keep.value; });
    const x = document.createElement("button"); x.type = "button"; x.className = "xbtn"; x.textContent = "\u2715"; x.title = "remove this clip";
    x.addEventListener("click", () => { basket.splice(i, 1); checked.delete(b.path); renderBasket(); refillLists(); });
    right.append(keep, x); row.append(label, right); box.appendChild(row);
  });
  $("bCount").textContent = basket.length ? basket.length + " clip(s)" : "";
}
async function dropNames(names) {
  if (!names.length) { bmsg("Nothing droppable detected."); return; }
  bmsg("Locating on disk: " + names.join(", ") + " ...");
  try {
    const { resolved } = await api("POST", "/api/resolve", { names });
    $("bChoices").replaceChildren(); let note = [];
    for (const n of names) {
      const m = resolved[n] || [];
      if (m.length === 1) addToBasket(m[0].path, n);
      else if (m.length === 0) note.push(n + ": not found in the media folders (use + Add clips or paste its path)");
      else {
        note.push(n + ": " + m.length + " matches, choose the right one below");
        for (const c of m) {
          const b = document.createElement("button"); b.type = "button"; b.className = "secondary"; b.textContent = n + " @ " + c.path.split("/").slice(-4, -1).join(" / "); b.title = c.path;
          b.addEventListener("click", () => { addToBasket(c.path, n); b.remove(); }); $("bChoices").appendChild(b);
        }
      }
    }
    bmsg(note.join(". "));
  } catch (e) { bmsg(e.message); }
}
async function addPaths(lines) {
  try {
    const { verified } = await api("POST", "/api/verify", { paths: lines });
    const bad = [];
    for (const v of verified) { if (v.ok) addToBasket(v.path, v.name); else bad.push(v.name || v.path); }
    bmsg(bad.length ? "Not a media file in a media folder: " + bad.join(", ") : "");
  } catch (e) { bmsg(e.message); }
}
const dz = $("dropzone");
for (const ev of ["dragover", "dragenter"]) dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("hot"); });
dz.addEventListener("dragleave", () => dz.classList.remove("hot"));
dz.addEventListener("drop", (e) => { e.preventDefault(); dz.classList.remove("hot"); dropNames([...e.dataTransfer.files].map((f) => f.name)); });
document.addEventListener("paste", (e) => {
  if (!me || (e.target && e.target.tagName === "INPUT")) return;
  const txt = (e.clipboardData && e.clipboardData.getData("text")) || "";
  const lines = txt.split(/\r?\n/).map((x) => x.trim()).filter((x) => x.startsWith("/"));
  if (lines.length) { e.preventDefault(); addPaths(lines); }
});
$("bAdd").addEventListener("click", () => {
  const lines = $("pastebox").value.split(/\r?\n/).map((x) => x.trim()).filter((x) => x.startsWith("/"));
  if (!lines.length) { bmsg("Paste full paths starting with / first."); return; }
  addPaths(lines); $("pastebox").value = "";
});
$("bPick").addEventListener("click", async () => {
  try {
    const r = await api("POST", "/api/pick", {});
    for (const c of r.clips) addToBasket(c.path, c.name);
    bmsg(r.refused.length ? "Not in a media folder: " + r.refused.join(", ") : "");
  } catch (e) { bmsg(e.message); }
});
$("bClear").addEventListener("click", () => { for (const b of basket) checked.delete(b.path); basket.length = 0; $("bChoices").replaceChildren(); bmsg(""); renderBasket(); refillLists(); });

/* ---- planned pieces (V3's strip) and the use-or-skip decision for flagged shots ---- */
const PALETTE = ["#ffb020", "#37d67a", "#4da3ff", "#ff7ad1", "#b58cff", "#ffd166", "#6fe3e1", "#ff8f5e"];
let lastPlan = null;
let reviewState = null;   /* { jobId, items: {piece: item}, verdicts: {piece: "accept"|"reject"}, selected } */
function drawStrip(plan) {
  const st = $("strip"); st.replaceChildren();
  const items = {}; (plan.items || []).forEach((it) => { items[it.piece] = it; });
  plan.pieces.forEach((p, i) => {
    const d = document.createElement("div"); d.className = "seg"; d.dataset.piece = String(i + 1);
    const w = (p.seconds / plan.total) * 100; d.style.width = w + "%"; d.style.background = PALETTE[p.index % PALETTE.length];
    const it = items[i + 1];
    d.title = (i + 1) + ". " + p.source + " from " + p.start + " s, " + p.seconds + " s" + (it && it.review ? " - FLAGGED for review" : "");
    d.textContent = w > 3.5 ? Math.round(p.seconds) + "s" : "";
    if (it && it.review) d.classList.add("flag");
    d.addEventListener("click", () => selectPiece(i + 1, plan));
    st.appendChild(d);
  });
}
function pieceText(n, plan) {
  const p = plan.pieces[n - 1], it = reviewState.items[n] || {};
  let t = "Piece " + n + " of " + plan.pieces.length + ": " + p.source + " from " + p.start + " s, " + p.seconds + " s.";
  if (it.reason) t += " " + it.reason + ".";
  if (typeof it.confidence === "number") t += " Confidence " + it.confidence.toFixed(2) + ".";
  if (it.cut_in) t += " Cut: " + it.cut_in + ".";
  if (it.doubts && it.doubts.length) t += " Doubts: " + it.doubts.join(", ") + ".";
  if (it.review) t += " FLAGGED: please look at this one.";
  const v = reviewState.verdicts[n];
  if (v) t += " Your verdict: " + (v === "accept" ? "looks right." : "wrong.");
  return t;
}
function paintVerdicts() {
  document.querySelectorAll("#strip .seg").forEach((el) => {
    const n = Number(el.dataset.piece), v = reviewState.verdicts[n];
    el.classList.toggle("ok", v === "accept"); el.classList.toggle("bad", v === "reject"); el.classList.toggle("sel", reviewState.selected === n);
  });
}
function selectPiece(n, plan) {
  if (!reviewState) return;
  reviewState.selected = n; $("pieceDetail").textContent = pieceText(n, plan); paintVerdicts();
}
async function sendVerdicts(list, plan) {
  if (!reviewState || !list.length) return;
  try {
    await api("POST", "/api/feedback", { job_id: reviewState.jobId, pieces: list });
    list.forEach((v) => { reviewState.verdicts[v.piece] = v.verdict; });
    $("pMsg").textContent = "Saved " + list.length + " verdict(s).";
    if (reviewState.selected) $("pieceDetail").textContent = pieceText(reviewState.selected, plan);
    paintVerdicts();
  } catch (e) { $("pMsg").textContent = e.message; }
}
function startReview(plan) {
  const has = plan.jobId && plan.items && plan.items.length;
  $("pieceReview").hidden = !has; $("pMsg").textContent = "";
  reviewState = has ? { jobId: plan.jobId, items: Object.fromEntries(plan.items.map((it) => [it.piece, it])), verdicts: {}, selected: null } : null;
  if (!has) return;
  const flagged = plan.items.filter((it) => it.review);
  $("pMsg").textContent = flagged.length ? flagged.length + " piece(s) flagged: red outline on the strip." : "Nothing flagged.";
  selectPiece(flagged.length ? flagged[0].piece : 1, plan);
  $("pOk").onclick = () => sendVerdicts([{ piece: reviewState.selected, verdict: "accept" }], plan);
  $("pBad").onclick = () => sendVerdicts([{ piece: reviewState.selected, verdict: "reject" }], plan);
  $("pRest").onclick = () => sendVerdicts(plan.items.filter((it) => !it.review && !reviewState.verdicts[it.piece]).map((it) => ({ piece: it.piece, verdict: "accept" })), plan);
}
async function previewPlan() {
  const b = autoBody(); $("aMsg").textContent = "";
  if (!b.clips.length) { $("aMsg").textContent = "Choose at least one clip first."; return; }
  b.output = "plan"; $("planBox").hidden = false; $("strip").replaceChildren(); $("decide").hidden = true; $("aplansend").hidden = true; $("pieceReview").hidden = true; reviewState = null;
  $("planMsg").textContent = "Planning...";
  try {
    const { id } = await api("POST", "/api/auto", b);
    for (;;) {
      await sleep(1000);
      const j = await api("GET", "/api/jobs/" + id);
      if (j.state === "done") return showPlan({ ...j.plan, jobId: id }, b);
      if (j.state === "failed" || j.state === "cancelled") { $("planMsg").textContent = "Plan " + j.state + ": " + (j.error || ""); return; }
      $("planMsg").textContent = "Planning... " + (j.progress || j.state);
    }
  } catch (e) { $("planMsg").textContent = e.message; }
}
function showPlan(plan, body) {
  drawStrip(plan); startReview(plan);
  const sent = { ...body }; delete sent.output;
  lastPlan = { seed: plan.seed, body: JSON.stringify(sent) };
  $("planMsg").textContent = plan.pieces.length + " piece(s), " + plan.total + " s" + (plan.notes.length ? ". " + plan.notes.join(". ") : "");
  const flagged = plan.flagged > 0 && body.mode === "auto";
  $("decide").hidden = !flagged;
  if (flagged) $("decideText").textContent = plan.flagged + " flagged shot(s) (dark, blown-out or blurred) are " + (plan.used_flagged ? "used." : "left out.");
  $("aplansend").hidden = false;
}
for (const [id, v] of [["dUse", "use"], ["dSkip", "skip"]]) $(id).addEventListener("click", () => { $("aqual").value = v; previewPlan(); });
$("aplan").addEventListener("click", previewPlan);
$("aplansend").addEventListener("click", async () => {
  const b = autoBody();
  if (!lastPlan || JSON.stringify(b) !== lastPlan.body) { $("aMsg").textContent = "The form changed since the preview. Press Preview plan again."; return; }
  b.seed = lastPlan.seed; await sendAuto(b, $("aMsg"));
});
async function sendAuto(body, msg) {
  try { await api("POST", "/api/auto", body); msg.textContent = "Sent. Follow it in the jobs list."; return true; }
  catch (err) { msg.textContent = err.message; return false; }
}
$("autoForm").addEventListener("submit", async (e) => { e.preventDefault(); $("aMsg").textContent = ""; await sendAuto(autoBody(), $("aMsg")); });
$("atimeline").addEventListener("click", async () => {
  $("aMsg").textContent = ""; const b = autoBody(); b.output = "timeline"; b.ref_layer = $("aref").checked;
  await sendAuto(b, $("aMsg"));
});
/* story queue: several stories prepared, then sent one after another */
const storyQueue = [];
function renderQueue() {
  const ul = $("aqueueList"); ul.replaceChildren();
  storyQueue.forEach((q, i) => {
    const li = document.createElement("li"); li.textContent = (i + 1) + ". " + (q.body.name || "(unnamed)") + " - " + q.body.mode + ", " + q.body.clips.length + " clip(s)";
    const x = document.createElement("button"); x.type = "button"; x.className = "secondary"; x.textContent = "Remove";
    x.addEventListener("click", () => { storyQueue.splice(i, 1); renderQueue(); }); li.appendChild(x); ul.appendChild(li);
  });
  $("aqueueBox").hidden = storyQueue.length === 0;
}
$("aqueue").addEventListener("click", () => {
  const b = autoBody();
  if (!b.clips.length) { $("aMsg").textContent = "Choose at least one clip first."; return; }
  $("aMsg").textContent = ""; storyQueue.push({ body: b }); renderQueue(); $("aname").value = "";
});
$("aclear").addEventListener("click", () => { storyQueue.length = 0; renderQueue(); });
$("asendall").addEventListener("click", async () => {
  $("aMsg").textContent = "";
  while (storyQueue.length) {
    const q = storyQueue[0];
    if (!(await sendAuto(q.body, $("aMsg")))) { $("aMsg").textContent = "Stopped at \"" + (q.body.name || "story") + "\": " + $("aMsg").textContent; break; }
    storyQueue.shift(); renderQueue();
  }
  if (!storyQueue.length) $("aMsg").textContent = "All stories sent. Follow them in the jobs list.";
});

/* ---- QC watch ---- */
async function loadQc() {
  if (!me) return;
  let q; try { q = await api("GET", "/api/qc"); } catch (e) { return; }
  $("qcBox").hidden = !q.available;
  if (!q.available) return;
  $("qcState").textContent = (q.enabled ? "ON" : "OFF") + ". Export finished programmes from Final Cut Pro into: " + q.stage_dir;
  const t = $("qcToggle"); t.hidden = me.role !== "admin"; t.textContent = q.enabled ? "Switch QC watch off" : "Switch QC watch on";
  t.onclick = async () => { try { await api("POST", "/api/settings", { qc_watch: !q.enabled }); loadQc(); } catch (e) { $("qcState").textContent = e.message; } };
  const sel = $("qcFile"), keep = sel.value; sel.replaceChildren(new Option("(files in the stage folder)", ""));
  for (const f of q.files || []) sel.appendChild(new Option(f.name, f.path));
  sel.value = [...sel.options].some((o) => o.value === keep) ? keep : "";
  const ul = $("qcEvents"); ul.replaceChildren();
  for (const ev of q.events.slice(0, 15)) {
    const li = document.createElement("li"), when = new Date(ev.when * 1000).toLocaleTimeString();
    li.textContent = when + "  " + ev.status + "  " + ev.name + "  " + ev.detail; ul.appendChild(li);
  }
}
$("qcFile").addEventListener("change", () => { if ($("qcFile").value) $("qcPath").value = $("qcFile").value; });
$("qcNow").addEventListener("click", async () => {
  const file = $("qcPath").value.trim() || $("qcFile").value;
  if (!file) { $("qcMsg").textContent = "Choose a file or paste its path first."; return; }
  try {
    const r = await api("POST", "/api/qc/file", { file });
    $("qcMsg").textContent = "QC started for " + r.started + ". The result appears in the list below.";
    setTimeout(loadQc, 1500);
  } catch (e) { $("qcMsg").textContent = e.message; }
});
$("qcPick").addEventListener("click", async () => {
  try { const r = await api("POST", "/api/pick", {}); if (r.clips && r.clips[0]) $("qcPath").value = r.clips[0].path; }
  catch (e) { $("qcMsg").textContent = e.message; }
});
if (["127.0.0.1", "localhost", "[::1]"].includes(location.hostname)) $("qcPick").hidden = false;   // the chooser opens on the server's screen
setInterval(loadQc, 5000);

/* ---- settings (admin) ---- */
async function loadSettings() {
  if (!me) return;
  let r; try { r = await api("GET", "/api/settings"); } catch (e) { return; }
  $("setForm").hidden = !r.can_edit;
  if (!r.can_edit) return;
  const v = r.settings;
  $("s_min").value = v.shot_min; $("s_max").value = v.shot_max; $("s_buf").value = v.buffer_seconds;
  $("s_q").checked = v.quality_filter; $("s_d").checked = v.dup_filter; $("s_tol").value = v.qc_tolerance_seconds;
}
$("setForm").addEventListener("submit", async (e) => {
  e.preventDefault(); $("setMsg").textContent = "";
  try {
    await api("POST", "/api/settings", { shot_min: Number($("s_min").value), shot_max: Number($("s_max").value),
      buffer_seconds: Number($("s_buf").value), quality_filter: $("s_q").checked, dup_filter: $("s_d").checked,
      qc_tolerance_seconds: Number($("s_tol").value) });
    $("setMsg").textContent = "Saved. New jobs use these settings.";
  } catch (err) { $("setMsg").textContent = err.message; }
});

/* ---- editors' verdicts (admin) ---- */
async function loadVerdicts() {
  if (!me || me.role !== "admin") { $("verdictBox").hidden = true; return; }
  let r; try { r = await api("GET", "/api/feedback/summary"); } catch (e) { $("verdictBox").hidden = true; return; }
  $("verdictBox").hidden = false;
  const body = $("verdictTable").tBodies[0]; body.replaceChildren();
  r.feedback.forEach((x) => {
    const tr = document.createElement("tr");
    cell(tr, x.mode || "?"); cell(tr, x.confidence); cell(tr, x.accepted); cell(tr, x.rejected);
    cell(tr, x.accept_rate == null ? "" : Math.round(x.accept_rate * 100) + "%");
    body.appendChild(tr);
  });
  $("verdictMsg").textContent = r.feedback.length ? "" : "No verdicts yet. They appear when editors tap Looks right or Wrong on a plan.";
}
$("verdictRefresh").addEventListener("click", loadVerdicts);

/* ---- sync check and waveform confirmation ---- */
const LANE_REF = () => getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#0b5fff";
const LANE_TGT = () => getComputedStyle(document.documentElement).getPropertyValue("--warn").trim() || "#9a6700";

function clearReview() { rv = null; $("review").hidden = true; $("syncMsg").textContent = ""; }
function soundChosen() { return $("sound").value !== ""; }
function updateSyncUi() { $("checkSync").hidden = !soundChosen(); if (!soundChosen()) clearReview(); }

async function checkSync() {
  const msg = $("syncMsg"); clearReview(); msg.className = "msg"; msg.textContent = "Checking sync...";
  $("checkSync").disabled = true;
  try {
    const { id } = await api("POST", "/api/sync", { clip: $("clip").value, audio: $("sound").value });
    const clip = $("clip").value, sound = $("sound").value;
    for (;;) {
      await new Promise((r) => setTimeout(r, 1000));
      const j = await api("GET", "/api/jobs/" + id);
      if (clip !== $("clip").value || sound !== $("sound").value) { msg.textContent = ""; return; }   // choice changed meanwhile
      if (j.state === "done") { openReview(id, clip, sound, j.sync); msg.textContent = ""; return; }
      if (j.state === "failed" || j.state === "cancelled") { msg.textContent = "Sync check " + j.state + ": " + (j.error || ""); return; }
      msg.textContent = "Checking sync... " + (j.progress || j.state);
    }
  } catch (e) { msg.textContent = e.message; }
  finally { $("checkSync").disabled = false; }
}

function openReview(jobId, clip, sound, data) {
  rv = { jobId, clip, sound, data, lagMs: data.lag_ms, focus: data.focus, span: 4, seq: 0 };
  $("review").hidden = false;
  $("confirm").checked = data.confident;                       // low confidence must be confirmed by hand
  $("confirm").disabled = false;
  const st = $("reviewStatus");
  st.className = data.confident ? "good" : "low";
  st.textContent = (data.confident ? "Matched with confidence " + data.ratio + "."
    : "LOW CONFIDENCE (ratio " + data.ratio + "). Look at the waveforms and pick the right match.")
    + (data.coverage_note ? " Note: " + data.coverage_note + "." : "");
  const cand = $("candidates"); cand.replaceChildren();
  data.candidates.forEach((c, i) => {
    const b = document.createElement("button"); b.type = "button"; b.className = "secondary";
    b.textContent = "Match " + (i + 1) + ": " + Waveform.formatLag(c.lag_ms, data.fps);
    b.addEventListener("click", () => { setLag(c.lag_ms); const lo = Math.max(0, -c.lag_ms / 1000); rv.focus = Math.max(rv.focus, lo); });
    cand.appendChild(b);
  });
  const nud = $("nudges"); nud.replaceChildren();
  const steps = [["-1 frame", -1, "f"], ["+1 frame", 1, "f"], ["-10 ms", -10, "ms"], ["+10 ms", 10, "ms"], ["-1 ms", -1, "ms"], ["+1 ms", 1, "ms"]];
  for (const [label, amount, unit] of steps) {
    const b = document.createElement("button"); b.type = "button"; b.className = "secondary"; b.textContent = label;
    b.addEventListener("click", () => setLag(rv.lagMs + (unit === "f" ? Waveform.framesToMs(amount, rv.data.fps) : amount)));
    nud.appendChild(b);
  }
  setLag(data.lag_ms);
}

function setLag(ms) {
  if (!rv) return;
  rv.lagMs = Math.round(ms * 10) / 10;
  $("lagMs").value = rv.lagMs;
  if (!rv.data.confident) $("confirm").checked = false;
  redraw();
}

function redraw() {
  if (!rv) return;
  const d = rv.data, fps = d.fps;
  const picked = d.candidates.findIndex((c) => Math.abs(c.lag_ms - rv.lagMs) < 0.05);
  [...$("candidates").children].forEach((b, i) => b.classList.toggle("picked", i === picked));
  // overview: picture-clip time on the x axis, the sound clip drawn at its offset
  const ov = $("overview"), c1 = ov.getContext("2d"), W1 = ov.width, H1 = ov.height;
  c1.clearRect(0, 0, W1, H1);
  const nb = d.overview.reference.length;
  Waveform.drawLane(c1, Waveform.columns(d.overview.reference, d.reference_seconds / nb, 0, 0, d.reference_seconds, W1), 0, H1 / 2, LANE_REF());
  Waveform.drawLane(c1, Waveform.columns(d.overview.target, d.target_seconds / d.overview.target.length, -rv.lagMs / 1000, 0, d.reference_seconds, W1), H1 / 2, H1 / 2, LANE_TGT());
  const win = Waveform.windowFor(rv.focus, rv.span, d.reference_seconds);
  c1.strokeStyle = LANE_REF(); c1.lineWidth = 2;
  c1.strokeRect((win.start / d.reference_seconds) * W1, 1, Math.max(2, (win.dur / d.reference_seconds) * W1), H1 - 2);
  $("lagMs").value = rv.lagMs;
  $("reviewStatus").dataset.lag = Waveform.formatLag(rv.lagMs, fps);
  loadDetail(win);
}

async function loadDetail(win) {
  const mySeq = ++rv.seq, d = rv.data, dt = $("detail"), c2 = dt.getContext("2d");
  try {
    const q = (clip, start) => api("GET", "/api/jobs/" + rv.jobId + "/wave?clip=" + clip + "&start=" + encodeURIComponent(start) + "&dur=" + encodeURIComponent(win.dur) + "&n=800");
    const [a, b] = await Promise.all([q("reference", win.start), q("target", win.start + rv.lagMs / 1000)]);
    if (!rv || mySeq !== rv.seq) return;                          // a newer request replaced this one
    c2.clearRect(0, 0, dt.width, dt.height);
    Waveform.drawLane(c2, Waveform.columns(a.peaks, win.dur / a.peaks.length, 0, 0, win.dur, dt.width), 0, dt.height / 2, LANE_REF());
    Waveform.drawLane(c2, Waveform.columns(b.peaks, win.dur / b.peaks.length, 0, 0, win.dur, dt.width), dt.height / 2, dt.height / 2, LANE_TGT());
    c2.fillStyle = getComputedStyle(document.body).color; c2.font = "12px system-ui, sans-serif";
    c2.fillText(win.start.toFixed(2) + " s", 4, 12); c2.fillText((win.start + win.dur).toFixed(2) + " s", dt.width - 60, 12);
    c2.fillText("offset " + Waveform.formatLag(rv.lagMs, d.fps), dt.width / 2 - 70, 12);
  } catch (e) { $("syncMsg").textContent = e.message; }
}

function show(user) {
  me = user;
  $("loginView").hidden = !!user; $("appView").hidden = !user; $("who").hidden = !user;
  if (user) {
    $("whoText").textContent = user.email + " (" + user.role + ")";
    $("destRow").hidden = !user.xdcam;                       // only when the server delivers XDCAM MXF
    $("adestRow").hidden = !user.xdcam;
    loadQc(); loadSettings(); loadVerdicts();
    const b = $("banner");
    b.hidden = ["supabase", "local", "open"].includes(user.kind);
    b.textContent = user.kind === "breakglass" ? "Break-glass local admin session. This sign-in is logged." : "Signed in from the offline cache.";
    $("bPick").hidden = !user.local_machine;                  // the Mac's file chooser opens on the server's own screen
    $("logout").hidden = !!user.open;
    if (user.open) $("whoText").textContent = "this Mac (no sign-in)";
    loadClips().catch((e) => { $("jobMsg").textContent = e.message; });
    live();
  } else if (source) { source.close(); }
}

$("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault(); $("loginMsg").textContent = "";
  try { const u = await api("POST", "/api/login", { email: $("email").value, password: $("password").value }); $("password").value = ""; show(u); }
  catch (err) { $("loginMsg").textContent = err.message; }
});
$("logout").addEventListener("click", async () => { try { await api("POST", "/api/logout", {}); } finally { show(null); } });
$("jobForm").addEventListener("submit", async (e) => {
  e.preventDefault(); $("jobMsg").textContent = "";
  const body = { clip: $("clip").value, name: $("name").value };
  body[$("mode").value] = $("ranges").value;
  if (!$("destRow").hidden) body.destination = $("dest").value;
  if (soundChosen()) {
    if (!rv || rv.clip !== $("clip").value || rv.sound !== $("sound").value) { $("jobMsg").textContent = "Check the sync with the picture's audio first."; return; }
    if (!$("confirm").checked) { $("jobMsg").textContent = "Tick the box to confirm that the two waveforms line up."; return; }
    body.audio = $("sound").value; body.audio_lag_ms = rv.lagMs;
  }
  try { await api("POST", "/api/jobs", body); $("ranges").value = ""; }
  catch (err) { $("jobMsg").textContent = err.message; }
});
$("sound").addEventListener("change", updateSyncUi);
$("clip").addEventListener("change", clearReview);
$("checkSync").addEventListener("click", checkSync);
$("lagMs").addEventListener("change", () => { const v = Number($("lagMs").value); if (Number.isFinite(v)) setLag(v); });
$("zoomIn").addEventListener("click", () => { if (rv) { rv.span = Math.max(0.25, rv.span / 2); redraw(); } });
$("zoomOut").addEventListener("click", () => { if (rv) { rv.span = Math.min(60, rv.span * 2); redraw(); } });
$("overview").addEventListener("click", (e) => {
  if (!rv) return;
  const r = $("overview").getBoundingClientRect();
  rv.focus = ((e.clientX - r.left) / r.width) * rv.data.reference_seconds; redraw();
});
$("everyone").addEventListener("change", async () => {
  if ($("everyone").checked) { try { const d = await api("GET", "/api/history"); renderJobs(d.jobs); } catch (e) { $("jobMsg").textContent = e.message; } }
});

api("GET", "/api/me").then(show, () => show(null));
