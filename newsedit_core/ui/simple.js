"use strict";
/* ClipPilot 6.5 simple screen: drop clips -> the edit is planned by itself -> Approve and send.
   It uses the same server calls as the advanced screen (/advanced). */
const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const PALETTE = ["#ffb020", "#37d67a", "#4da3ff", "#ff7ad1", "#b58cff", "#ffd166", "#6fe3e1", "#ff8f5e"];
const FALLBACK = { quality: "skip", strategy: "scored", variety: true, tighten: "standard", fillers: false, wide_every: 20, wide_len: 4, words: true };
const localServer = ["127.0.0.1", "localhost", "[::1]"].includes(location.hostname);
const MODE_NAME = { auto: "Auto Shots", interview: "Interview", block: "One Block", story_order: "Story Order" };

let me = null, platform = "";
const clips = [];                       // { path, name }
let preset = "package", durTouched = false, qualityOverride = null, cleanupSkip = [];
let jobState = null, planFailedFlag = false;
let suggestedEvidence = null;
const roles = {}, roleLocked = new Set();                       // clip path -> "speaker" | "anchor" | "wide"
let suggested = null, rec = null, plan = null, planBody = "", planSeq = 0, planJobId = null, timer = null, sentJob = null, busySending = false;

async function api(method, path, body) {
  const opt = { method, credentials: "same-origin", headers: {} };
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(path, opt);
  let data = {};
  try { data = await r.json(); } catch (e) { /* no body */ }
  if (!r.ok) { const err = new Error(data.error || ("Error " + r.status)); err.status = r.status; throw err; }
  return data;
}
const isPathLine = (x) => /^(\/|[A-Za-z]:[\\/]|\\\\)/.test(x);          // /Users/..  C:\Media\..  \\server\share\..
const baseName = (p) => p.split(/[\\/]/).pop();
const stem = (n) => n.replace(/\.[^.]+$/, "");
const safeName = (s) => (s || "").replace(/[^A-Za-z0-9 _.\-]+/g, "_").replace(/^[^A-Za-z0-9]+/, "").slice(0, 80);

/* ---------- which edit type: the person's choice, else the program's guess ---------- */
function mode() {
  const chosen = $("type").value || suggested || "auto";
  if (chosen === "interview" && clips.length < 2) return "auto";
  return chosen;
}
function say(text, bad) { const s = $("status"); s.textContent = text || ""; s.classList.toggle("bad", !!bad); }

/* ---------- progress bar: each step turns green when it is done ---------- */
function flowRender() {
  const sent = !!sentJob, failed = jobState === "failed", done = jobState === "done";
  const st = [
    clips.length > 0 || sent ? "done" : "cur",
    sent || plan ? "done" : !clips.length ? "pend" : planFailedFlag ? "fail" : "cur",
    sent ? "done" : plan ? "cur" : "pend",
    !sent ? "pend" : done ? "done" : failed ? "fail" : "cur",
    done ? "done" : "pend"];
  [...$("flow").children].forEach((li, i) => {
    li.className = st[i] === "pend" ? "" : st[i];
    li.querySelector(".dot").textContent = st[i] === "done" ? "\u2713" : st[i] === "fail" ? "!" : String(i + 1);
  });
  $("flowHint").textContent = failed ? "Something went wrong. See the message below."
    : done ? "All done." : sent ? "Cutting your story ..."
    : plan ? "Check the plan, then press Approve and send."
    : planFailedFlag ? "The plan could not be made. See the message below."
    : clips.length ? "Planning your edit ..." : "Drop your clips to begin.";
}

/* ---------- folders ClipPilot may read clips from ---------- */
let rootsInfo = { roots: [], added: [], can_edit: false };
async function loadRoots() {
  try { rootsInfo = await api("GET", "/api/folders"); } catch (e) { return; }
  const ul = $("rootList"); ul.replaceChildren();
  for (const r of rootsInfo.roots) {
    const li = document.createElement("li"); li.textContent = r;
    if (rootsInfo.can_edit && rootsInfo.added.includes(r)) {
      const x = document.createElement("button"); x.type = "button"; x.className = "link"; x.textContent = "remove";
      x.addEventListener("click", async () => { try { rootsInfo = await api("POST", "/api/folders/remove", { path: r }); loadRoots(); } catch (e) { $("rootMsg").textContent = e.message; } });
      li.append(" ", x);
    }
    ul.appendChild(li);
  }
  $("rootAddRow").hidden = !rootsInfo.can_edit;
}
$("rootAdd").addEventListener("click", async () => {
  $("rootMsg").textContent = "";
  try { rootsInfo = await api("POST", "/api/folders", { path: $("rootPath").value }); $("rootPath").value = ""; $("rootMsg").textContent = "Added. Now drop the clip again."; $("rootMsg").style.color = "var(--ok)"; loadRoots(); }
  catch (e) { $("rootMsg").style.color = ""; $("rootMsg").textContent = e.message; }
});
function folderHelp(missing) {                       // tell the person exactly where ClipPilot looked and what to do
  $("foldersBox").open = true; loadRoots();
  const where = rootsInfo.roots.length ? rootsInfo.roots.join(", ") : "none set";
  return missing + " not found in the folders ClipPilot looks in (" + where + "). " + (rootsInfo.can_edit
    ? "Add the clip's folder below, then drop the clip again, or copy the clip into one of those folders."
    : "Copy the clip into one of those folders, or ask an admin to add its folder.");
}

/* ---------- clips in ---------- */
function addClip(path, name) {
  if (clips.some((c) => c.path === path)) { $("addMsg").textContent = "Already added: " + name; return false; }
  clips.push({ path, name: name || baseName(path) }); changed(true); return true;
}
function removeClip(i) { clips.splice(i, 1); changed(true); }
function renderClips() {
  const box = $("clips"); box.replaceChildren();
  clips.forEach((c, i) => {
    const chip = document.createElement("div"); chip.className = "chip";
    const n = document.createElement("b"); n.textContent = String(i + 1);
    const t = document.createElement("span"); t.textContent = c.name; t.title = c.path;
    const x = document.createElement("button"); x.type = "button"; x.textContent = "\u2715"; x.title = "Remove"; x.addEventListener("click", () => removeClip(i));
    chip.append(n, t, x); box.appendChild(chip);
  });
  for (const b of document.querySelectorAll("#folderList button")) b.classList.toggle("sel", clips.some((c) => c.path === b.dataset.path));
  $("controls").hidden = clips.length === 0;
  flowRender();
}
async function dropNames(names) {
  if (!names.length) { $("addMsg").textContent = "Nothing droppable detected."; return; }
  $("addMsg").textContent = "Finding " + names.join(", ") + " ...";
  try {
    const { resolved } = await api("POST", "/api/resolve", { names });
    const notes = [], missing = [];
    for (const n of names) {
      const m = resolved[n] || [];
      if (m.length === 1) addClip(m[0].path, n);
      else if (m.length === 0) missing.push(n);
      else notes.push(n + ": " + m.length + " copies found, use \"Pick from the media folder\" to choose one");
    }
    if (missing.length) { await loadRoots(); notes.unshift(folderHelp(missing.join(", "))); }
    $("addMsg").textContent = notes.join(". ");
  } catch (e) { $("addMsg").textContent = e.message; }
}
async function addPaths(lines) {
  try {
    const { verified } = await api("POST", "/api/verify", { paths: lines });
    const bad = [];
    for (const v of verified) { if (v.ok) addClip(v.path, v.name); else bad.push(v.name || v.path); }
    if (bad.length) await loadRoots();
    $("addMsg").textContent = bad.length ? folderHelp(bad.join(", ")) : "";
  } catch (e) { $("addMsg").textContent = e.message; }
}
const dz = $("drop");
for (const ev of ["dragover", "dragenter"]) dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("hot"); });
dz.addEventListener("dragleave", () => dz.classList.remove("hot"));
dz.addEventListener("drop", (e) => { e.preventDefault(); dz.classList.remove("hot"); dropNames([...e.dataTransfer.files].map((f) => f.name)); });
document.addEventListener("paste", (e) => {
  if (!me || (e.target && ["INPUT", "TEXTAREA"].includes(e.target.tagName))) return;
  const txt = (e.clipboardData && e.clipboardData.getData("text")) || "";
  const lines = txt.split(/\r?\n/).map((x) => x.trim()).filter(isPathLine);
  if (lines.length) { e.preventDefault(); addPaths(lines); }
});
$("pathAdd").addEventListener("click", () => {
  const lines = $("pastebox").value.split(/\r?\n/).map((x) => x.trim()).filter(isPathLine);
  if (!lines.length) { $("addMsg").textContent = "Paste full paths first (for example /Users/me/clip.mp4 or C:\\Media\\clip.mp4)."; return; }
  addPaths(lines); $("pastebox").value = "";
});
$("pickBtn").addEventListener("click", async () => {
  try { const r = await api("POST", "/api/pick", {}); for (const c of r.clips) addClip(c.path, c.name); $("addMsg").textContent = r.refused.length ? "Not in a media folder: " + r.refused.join(", ") : ""; }
  catch (e) { $("addMsg").textContent = e.message; }
});
$("folderBtn").addEventListener("click", async () => {
  const box = $("folderBox"); box.hidden = !box.hidden; if (box.hidden) return;
  try {
    const { clips: found } = await api("GET", "/api/clips");
    const list = $("folderList"); list.replaceChildren();
    $("folderMsg").textContent = found.length ? "Tap a clip to add it. Tap again to remove it." : "No clips listed here. Drop them on the box above, or paste their paths.";
    for (const c of found.slice(0, 200)) {
      const b = document.createElement("button"); b.type = "button"; b.textContent = c.name; b.title = c.path; b.dataset.path = c.path;
      b.addEventListener("click", () => { const i = clips.findIndex((x) => x.path === c.path); if (i >= 0) removeClip(i); else addClip(c.path, c.name); });
      list.appendChild(b);
    }
    renderClips();
  } catch (e) { $("folderMsg").textContent = e.message; }
});

/* ---------- controls ---------- */
for (const b of document.querySelectorAll("#presets button")) b.addEventListener("click", () => {
  preset = b.dataset.p; durTouched = false; $("dur").value = "";
  for (const o of document.querySelectorAll("#presets button")) o.classList.toggle("on", o === b);
  changed(false);
});
$("dur").addEventListener("change", () => { durTouched = $("dur").value.trim() !== ""; changed(false); });
$("dur").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("dur").blur(); } });
for (const id of ["tighten", "fillers", "insync"]) $(id).addEventListener("change", () => changed(false));
for (const b of document.querySelectorAll("#typeChips button")) b.addEventListener("click", () => { $("type").value = b.dataset.t; changed(true); });
$("output").addEventListener("change", () => { /* the result does not change the plan */ });
$("name").addEventListener("change", () => { /* the name does not change the plan */ });

/* something changed: forget the old plan and plan again by itself, after a short pause */
function changed(clipsChanged) {
  if (clipsChanged) { suggested = null; qualityOverride = null; cleanupSkip = []; }
  renderClips(); invalidate();
  clearTimeout(timer);
  if (!clips.length) { say(""); return; }
  say("Getting ready ...");
  timer = setTimeout(() => replan(clipsChanged), clipsChanged ? 1500 : 500);
}
function invalidate() {
  planSeq++; plan = null; planBody = ""; planFailedFlag = false; $("approve").disabled = true; $("planCard").hidden = true; flowRender();
  if (planJobId != null) { api("POST", "/api/jobs/" + planJobId + "/cancel", {}).catch(() => {}); planJobId = null; }
}

/* ---------- recommended settings, filled by the program ---------- */
async function getRec(m) {
  try { return await api("POST", "/api/recommend", { mode: m, preset, clips: clips.map((c) => c.path) }); }
  catch (e) { return { settings: FALLBACK, dur: null, notes: [], suggest_mode: null, failed: e.message }; }
}
async function prepare(clipsChanged) {
  const asked = $("type").value || "auto";
  let r = await getRec(asked);
  if (!$("type").value && clipsChanged) { suggested = r.suggest_mode === "interview" ? "interview" : null; suggestedEvidence = suggested ? (r.evidence || "length") : null; }
  const m = mode();
  if (m !== asked) r = await getRec(m);
  rec = r;
  const s = r.settings || FALLBACK;
  $("wideRow").hidden = m !== "interview";
  for (const id of ["tightRow", "fillRow", "syncRow"]) $(id).hidden = m !== "interview";
  $("dur").disabled = m === "block" || m === "interview";
  $("dur").placeholder = m === "block" || m === "interview" ? "not needed" : String(r.dur || 60);
  if (m === "block" || m === "interview") $("dur").value = "";
  else if (!durTouched && r.dur) $("dur").value = String(r.dur);
  if (m === "interview") {
    applyLook(r.look); renderRoles();
    if (clipsChanged || !$("tighten").dataset.set) { $("tighten").value = s.tighten || "standard"; $("fillers").checked = !!s.fillers; $("tighten").dataset.set = "1"; }
  }
  showType(m);
  return { m, s, r };
}

/* ---------- who is on each camera (interview, panel, debate) ---------- */
function guessRole(name) {                         // only from the file name: "wide", "WS", "2shot", "master" / "anchor", "host"
  const n = " " + name.toLowerCase().replace(/[._\-]+/g, " ") + " ";
  if (/ (wide|ws|2 ?shot|two ?shot|master|group) /.test(n)) return "wide";
  if (/ (anchor|host|presenter|moderator) /.test(n)) return "anchor";
  return "speaker";
}
function lookText(look) {
  if (!look || !look.people) return "";
  return " The pictures show " + look.people + (look.people === 1 ? " person" : " people") + (look.people >= 3 ? " (a panel or debate)" : "")
    + (look.wide != null ? ", and camera " + (look.wide + 1) + " looks like the wide shot." : ".");
}
function applyLook(look) {                          // what the pictures show: the camera that sees several people together is the wide shot
  for (const c of clips) if (!roles[c.path]) roles[c.path] = guessRole(c.name);
  if (!look || look.wide == null || !clips[look.wide]) return;
  const w = clips[look.wide];
  if (roleLocked.has(w.path) || roles[w.path] !== "speaker" || clips.some((c) => roles[c.path] === "wide")) return;
  roles[w.path] = "wide";
}
function renderRoles() {
  const box = $("roles"); box.replaceChildren();
  clips.forEach((c, i) => {
    if (!roles[c.path]) roles[c.path] = guessRole(c.name);
    const row = document.createElement("div"); row.className = "roleRow";
    const t = document.createElement("span"); t.textContent = (i + 1) + ": " + c.name; t.title = c.path;
    const sel = document.createElement("select");
    for (const [v, label] of [["speaker", "Speaker"], ["anchor", "Anchor (host)"], ["wide", "Wide shot"]]) { const o = document.createElement("option"); o.value = v; o.textContent = label; sel.appendChild(o); }
    sel.value = roles[c.path];
    sel.addEventListener("change", () => {
      roles[c.path] = sel.value; roleLocked.add(c.path);
      if (sel.value === "wide") for (const o of clips) if (o !== c && roles[o.path] === "wide") roles[o.path] = "speaker";
      changed(false);
    });
    row.append(t, sel); box.appendChild(row);
  });
}
const wideIndex = () => clips.findIndex((c) => roles[c.path] === "wide");
const anchorIndexes = () => clips.map((c, i) => (roles[c.path] === "anchor" ? i : -1)).filter((i) => i >= 0);

const TYPE_WHY = {
  auto: "several different shots, so it builds a story from the best pieces.",
  interview: "several cameras at one interview, panel or debate.",
  block: "you want every shot kept at full length.",
  story_order: "you want the shots kept in sequence."
};
function showType(m) {                               // always say which type is in use, why, and how to change it
  const note = $("typeNote"), manual = $("type").value;
  for (const b of document.querySelectorAll("#typeChips button")) b.classList.toggle("on", b.dataset.t === m);
  note.hidden = false; note.className = "note typeNote"; note.replaceChildren();
  let text;
  if (manual) {
    text = manual === "interview" && m !== "interview"
      ? "Interview needs 2 or more cameras, so this is cut as Auto Shots."
      : "You chose " + MODE_NAME[m] + ": " + TYPE_WHY[m];
  } else if (m === "interview") {
    text = suggestedEvidence === "audio"
      ? "ClipPilot chose Interview: the sound of these clips matches (several cameras at one interview, panel or debate). Check who is on each camera below."
      : "ClipPilot chose Interview, but it is only a guess from the clip lengths. If it is wrong, tap another type.";
    text += lookText(rec && rec.look);
  } else {
    text = "ClipPilot chose Auto Shots: " + TYPE_WHY.auto + " If it is wrong, tap another type.";
  }
  note.append(text);
  if (manual) {
    const b = document.createElement("button"); b.type = "button"; b.className = "link"; b.textContent = "Let ClipPilot decide";
    b.addEventListener("click", () => { $("type").value = ""; changed(true); });
    note.append(" ", b);
  }
}

function bodyFor({ m, s }) {
  const name = safeName($("name").value) || safeName(stem(clips[0].name)) || "story";
  const b = { mode: m, clips: clips.map((c) => c.path), name };
  if (!$("destRow").hidden) b.destination = $("dest").value;
  if (m === "interview") {
    b.wide = wideIndex(); b.anchors = anchorIndexes(); b.pattern = ""; b.insync = $("insync").checked; b.accept_sync = false; b.words = s.words !== false;
    b.tighten = $("tighten").value; b.fillers = $("fillers").checked;
    if (s.wide_every > 0) { b.wide_every = s.wide_every; b.wide_len = s.wide_len || 4; }
    if (cleanupSkip.length) b.cleanup_skip = cleanupSkip;
  } else {
    if (m !== "block" && $("dur").value.trim()) b.dur = $("dur").value.trim();
    b.buffer = false; b.quality = qualityOverride || s.quality || "skip"; b.variety = s.variety !== false; b.protect = "";
    if (m === "auto") { b.strategy = s.strategy || "scored"; b.story_text = ""; b.clip_notes = ""; }
  }
  return b;
}

/* ---------- plan ---------- */
async function replan(clipsChanged) {
  if (!clips.length || !me) return;
  const seq = ++planSeq;
  let prep;
  try { prep = await prepare(clipsChanged); } catch (e) { say(e.message, true); return; }
  if (seq !== planSeq) return;
  const m = prep.m;
  if ((m === "auto" || m === "story_order") && !$("dur").value.trim()) { say("Type the length, for example 60 or 1:30.", true); return; }
  const body = bodyFor(prep); body.output = "plan";
  say("Working out the best edit ...");
  try {
    const { id } = await api("POST", "/api/auto", body); planJobId = id;
    for (;;) {
      await sleep(1000);
      if (seq !== planSeq) return;
      const j = await api("GET", "/api/jobs/" + id);
      if (seq !== planSeq) return;
      if (j.state === "done") { planJobId = null; const sent = { ...body }; delete sent.output; return showPlan({ ...j.plan, jobId: id }, sent, prep); }
      if (j.state === "failed" || j.state === "cancelled") { planJobId = null; return planFailed(j.error || j.state, m); }
      say("Working out the best edit ... " + (j.progress || ""));
    }
  } catch (e) { if (seq === planSeq) { planJobId = null; planFailed(e.message, m); } }
}
function planFailed(msg, m) {
  planFailedFlag = true; flowRender();
  say("Could not plan the edit: " + msg, true);
  if (m === "interview" && /match the audio|sync/i.test(msg) && !$("insync").checked) {
    const b = document.createElement("button"); b.type = "button"; b.className = "link"; b.textContent = "The cameras started together: try again";
    b.addEventListener("click", () => { $("more").open = true; $("insync").checked = true; changed(false); });
    $("status").append(" ", b);
  }
}
function showPlan(p, sentBody, prep) {
  plan = { ...p, seed: p.seed, asof: p.memory_asof }; planBody = JSON.stringify(sentBody);
  $("planCard").hidden = false;
  drawStrip(p);
  const n = p.pieces.length;
  $("planLine").textContent = MODE_NAME[prep.m] + ": " + n + " piece" + (n === 1 ? "" : "s") + ", " + p.total + " s" + ((p.notes || []).length ? ". " + p.notes.join(". ") : "");
  $("pieceLine").textContent = "Tap a piece to see why it is there.";
  const warn = $("warn"); warn.replaceChildren();
  for (const w of (p.warnings || [])) { const li = document.createElement("li"); li.textContent = w.message; warn.appendChild(li); }
  warn.hidden = !warn.children.length;
  const flagged = p.flagged > 0 && prep.m === "auto";
  $("flagLine").hidden = !flagged;
  if (flagged) {
    $("flagText").textContent = p.flagged + " poor shot" + (p.flagged === 1 ? "" : "s") + " (dark, blown-out or blurred) " + (p.used_flagged ? "used." : "left out.");
    $("flagBtn").textContent = p.used_flagged ? "Leave them out" : "Use them anyway";
    $("flagBtn").dataset.to = p.used_flagged ? "skip" : "use";
  }
  showCleanup(p);
  say(""); $("approve").disabled = false; flowRender(); $("audioBox").hidden = false; mixCheck();
  $("approve").textContent = approveText();
}
$("flagBtn").addEventListener("click", () => { qualityOverride = $("flagBtn").dataset.to; changed(false); });
$("output").addEventListener("change", () => { if (plan) $("approve").textContent = approveText(); });

/* ---------- voice-over and music: file, start, end and level in dB for each ---------- */
const tracks = { vo: null, bgm: null };                 // { path, name }
const LABEL = { vo: "voice-over", bgm: "music" };
function parseT(v) {
  v = String(v || "").trim().toLowerCase().replace(/s$/, "").trim();
  if (!v) return null;
  if (!/^\d+(\.\d+)?(:[0-5]?\d(\.\d+)?){0,2}$/.test(v)) return NaN;
  return v.split(":").reduce((a, p) => a * 60 + parseFloat(p), 0);
}
function showTrack(role) {
  const t = tracks[role];
  $(role + "Name").textContent = t ? "Using: " + t.name : "";
  $(role + "Clear").hidden = !t;
  mixCheck();
}
async function findAudio(role, raw) {
  const v = (raw !== undefined ? raw : $(role + "File").value).trim().replace(/^["']|["']$/g, "");
  if (!v) { $("mixMsg").textContent = "Type the file name or paste its full path first."; return; }
  $("mixMsg").textContent = "";
  try {
    let hit = null, why = "";
    if (isPathLine(v)) {
      const { verified } = await api("POST", "/api/verify", { paths: [v], kind: "audio" });
      if (verified[0].ok) hit = { path: verified[0].path, name: verified[0].name }; else why = folderHelp(v);
    } else {
      const { resolved } = await api("POST", "/api/resolve", { names: [v], kind: "audio" });
      const m = resolved[v] || resolved[baseName(v)] || [];
      if (m.length === 1) hit = { path: m[0].path, name: baseName(m[0].path) };
      else if (m.length === 0) why = folderHelp(v);
      else why = m.length + " files are called " + v + ". Paste the full path of the one you want.";
    }
    if (hit) { tracks[role] = hit; $(role + "File").value = ""; showTrack(role); } else { $("mixMsg").textContent = why; }
  } catch (e) { $("mixMsg").textContent = e.message; }
}
for (const role of ["vo", "bgm"]) {
  $(role + "Find").addEventListener("click", () => findAudio(role));
  $(role + "File").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); findAudio(role); } });
  $(role + "Clear").addEventListener("click", () => { tracks[role] = null; showTrack(role); });
  const box = $(role + "Track");
  box.addEventListener("dragover", (e) => { e.preventDefault(); box.classList.add("hot"); });
  box.addEventListener("dragleave", () => box.classList.remove("hot"));
  box.addEventListener("drop", (e) => { e.preventDefault(); e.stopPropagation(); box.classList.remove("hot"); const f = e.dataTransfer.files[0]; if (f) findAudio(role, f.name); });
  for (const f of ["Start", "End", "Db", "Fade", "From"]) { const el = $(role + f); if (el) el.addEventListener("input", mixCheck); }
}
for (const id of ["natDb", "duckDb"]) $(id).addEventListener("input", mixCheck);
function mixSpec() {                                      // what the server gets: the raw settings, it validates them again
  if (!tracks.vo && !tracks.bgm) return null;
  const one = (role) => tracks[role] && { path: tracks[role].path, start: $(role + "Start").value, end: $(role + "End").value,
    db: $(role + "Db").value, fade: $(role + "Fade").value, from: $(role + "From") ? $(role + "From").value : "" };
  return { vo: one("vo"), bgm: one("bgm"), nat_db: $("natDb").value, duck_db: $("duckDb").value };
}
function mixError() {                                     // "" when fine; otherwise why the approve button must wait
  const total = plan ? Number(plan.total) : null;
  for (const role of ["vo", "bgm"]) {
    if (!tracks[role]) continue;
    const s = parseT($(role + "Start").value), e = parseT($(role + "End").value), f = parseT($(role + "From").value);
    const db = $(role + "Db").value.trim(), L = LABEL[role];
    if (Number.isNaN(s) || Number.isNaN(e) || Number.isNaN(f)) return L + ": a time must look like 5, 0:05 or 1:30.";
    if (db && (!Number.isFinite(Number(db)) || Number(db) < -60 || Number(db) > 12)) return L + ": the level must be a number from -60 to 12 dB.";
    if (e !== null && e <= (s || 0)) return L + ": the end must be after the start.";
    if (total !== null && (s || 0) >= total - 0.05) return L + " starts at " + (s || 0) + " s but the video is only " + total.toFixed(1) + " s long.";
    if (total !== null && e !== null && e > total + 0.05) return L + " ends at " + e + " s but the video is only " + total.toFixed(1) + " s long.";
  }
  for (const [id, lab] of [["natDb", "clips' own sound"], ["duckDb", "music dip"]]) {
    const x = $(id).value.trim();
    if (x && (!Number.isFinite(Number(x)) || Number(x) > 0 || Number(x) < -60)) return lab + ": use a negative number of dB, such as -12.";
  }
  return "";
}
function mixCheck() {
  const err = mixError();
  $("mixMsg").style.color = ""; $("mixMsg").textContent = err;
  if (plan && !busySending) $("approve").disabled = !!err;
  if (plan && !err && (tracks.vo || tracks.bgm)) $("approve").textContent = approveText() + " (with sound mix)";
  else if (plan) $("approve").textContent = approveText();
}

const approveText = () => "Approve and send" + ($("output").value === "render" ? " to playout" : platform === "darwin" ? " to Final Cut" : "");
const mmss = (t) => Math.floor(t / 60) + ":" + String(Math.floor(t % 60)).padStart(2, "0");
function showCleanup(p) {
  const c = p.cleanup, box = $("clean"), list = $("cleanList"); list.replaceChildren(); $("cleanApply").hidden = true;
  if (!c || !c.items || !c.items.length) { box.hidden = true; return; }
  box.hidden = false;
  $("cleanSum").textContent = "Removed " + c.pauses + " long pause" + (c.pauses === 1 ? "" : "s") + " and " + c.fillers + " filler word" + (c.fillers === 1 ? "" : "s") + " (" + c.removed_s + " s). Review";
  for (const it of c.items) {
    const lab = document.createElement("label"), cb = document.createElement("input");
    cb.type = "checkbox"; cb.checked = !it.skipped; cb.dataset.id = it.id;
    cb.addEventListener("change", () => { $("cleanApply").hidden = false; });
    lab.append(cb, " " + (it.kind === "pause" ? "Pause at " + mmss(it.from_s) + ", " + it.seconds + " s taken out" : "\u201c" + it.text + "\u201d at " + mmss(it.from_s) + ", " + it.seconds + " s taken out"));
    list.appendChild(lab);
  }
}
$("cleanApply").addEventListener("click", () => {
  cleanupSkip = [...document.querySelectorAll("#cleanList input[data-id]")].filter((b) => !b.checked).map((b) => b.dataset.id);
  changed(false);
});
function drawStrip(p) {
  const st = $("strip"); st.replaceChildren();
  const items = {}; (p.items || []).forEach((it) => { items[it.piece] = it; });
  p.pieces.forEach((pc, i) => {
    const d = document.createElement("div"); d.className = "seg"; d.dataset.piece = String(i + 1);
    const w = (pc.seconds / p.total) * 100; d.style.width = w + "%"; d.style.background = PALETTE[pc.index % PALETTE.length];
    const it = items[i + 1];
    d.title = (i + 1) + ". " + pc.source + " from " + pc.start + " s, " + pc.seconds + " s";
    d.textContent = w > 4 ? Math.round(pc.seconds) + "s" : "";
    if (it && it.review) d.classList.add("flag");
    d.addEventListener("click", () => {
      for (const o of st.children) o.classList.toggle("sel", o === d);
      let t = "Piece " + (i + 1) + " of " + p.pieces.length + ": " + pc.source + " from " + pc.start + " s, " + pc.seconds + " s.";
      if (it && it.reason) t += " " + it.reason + ".";
      if (it && it.cut_in) t += " Cut: " + it.cut_in + ".";
      if (it && it.doubts && it.doubts.length) t += " Doubts: " + it.doubts.join(", ") + ".";
      if (it && it.review) t += " Flagged: please look at this one.";
      $("pieceLine").textContent = t;
    });
    st.appendChild(d);
  });
}

/* ---------- approve and send: one button ---------- */
$("approve").addEventListener("click", async () => {
  if (!plan || busySending) return;
  busySending = true; $("approve").disabled = true;
  const b = JSON.parse(planBody);
  if (plan.seed != null) b.seed = plan.seed;
  if (plan.asof != null) b.memory_asof = plan.asof;
  b.output = $("output").value;
  if (b.output === "timeline") b.ref_layer = true;
  const mx = mixSpec(); if (mx) b.mix = mx;
  try {
    const r = await api("POST", "/api/auto", b);
    sentJob = { id: r.id, name: b.name, output: b.output, opened: false }; jobState = "running"; flowRender();
    $("planCard").hidden = true; $("audioBox").hidden = true; $("foldersBox").hidden = true; $("controls").hidden = true; $("drop").hidden = true; $("clips").hidden = true; $("pathBox").hidden = true; $("folderBox").hidden = true; $("addMsg").textContent = "";
    $("sentCard").hidden = false; say(""); followJob();
  } catch (e) { say(e.message, true); $("approve").disabled = false; }
  busySending = false;
});
async function followJob() {
  const job = sentJob, line = $("sentLine"), acts = $("sentActions");
  line.className = "sentLine"; acts.replaceChildren();
  for (;;) {
    let j;
    try { j = await api("GET", "/api/jobs/" + job.id); } catch (e) { line.textContent = e.message; line.classList.add("bad"); return; }
    if (job !== sentJob) return;
    const wl = $("sentWarn"); wl.replaceChildren();
    for (const w of (j.warnings || [])) { const li = document.createElement("li"); li.textContent = w; wl.appendChild(li); }
    wl.hidden = !wl.children.length;
    if (j.state === "done") {
      jobState = "done"; flowRender();
      line.textContent = j.timeline ? "Done. Your timeline is ready." : "Done. Sent to playout."; line.classList.add("done");
      if (j.timeline) {
        const a = document.createElement("a"); a.href = "/api/timelines/" + encodeURIComponent(j.timeline); a.textContent = "Download timeline"; a.setAttribute("download", j.timeline); acts.appendChild(a);
        if (localServer) {
          const o = document.createElement("button"); o.type = "button"; o.textContent = platform === "darwin" ? "Open in Final Cut Pro" : "Open timeline";
          const open = async () => { try { await api("POST", "/api/timelines/" + encodeURIComponent(j.timeline) + "/open", {}); } catch (e) { line.textContent = e.message; } };
          o.addEventListener("click", open); acts.appendChild(o);
          if (!job.opened) { job.opened = true; open(); }
        }
      }
      return;
    }
    if (j.state === "failed" || j.state === "cancelled") { jobState = "failed"; flowRender(); line.textContent = "The job " + j.state + ": " + (j.error || j.message || ""); line.classList.add("bad"); return; }
    line.textContent = (j.state === "waiting" ? "Waiting to deliver" : "Working") + (j.progress ? " ... " + j.progress : " ...");
    await sleep(1500);
  }
}
$("again").addEventListener("click", () => {
  tracks.vo = tracks.bgm = null; for (const r of ["vo", "bgm"]) { for (const f of ["File", "Start", "End", "Db", "Fade", "From"]) { const el = $(r + f); if (el) el.value = ""; } showTrack(r); }
  $("natDb").value = ""; $("duckDb").value = ""; $("audioBox").hidden = true;
  sentJob = null; jobState = null; planFailedFlag = false; clips.length = 0; roleLocked.clear(); for (const k of Object.keys(roles)) delete roles[k]; durTouched = false; $("dur").value = ""; $("name").value = ""; $("type").value = ""; suggested = null; qualityOverride = null; cleanupSkip = [];
  $("sentCard").hidden = true; $("drop").hidden = false; $("clips").hidden = false; $("pathBox").hidden = false; say("");
  renderClips(); invalidate();
});

/* ---------- sign in ---------- */
function show(user) {
  me = user;
  $("loginView").hidden = !!user; $("appView").hidden = !user; $("who").hidden = !user;
  if (user) {
    platform = user.platform || "";
    $("whoText").textContent = user.open ? "this computer" : user.email;
    if (platform !== "darwin") $("output").querySelector("option[value=timeline]").textContent = "Timeline file (.fcpxml)";
    flowRender(); loadRoots(); $("logout").hidden = !!user.open; $("destRow").hidden = !user.xdcam; $("pickBtn").hidden = !user.local_machine;
  }
}
$("loginForm").addEventListener("submit", async (e) => {
  e.preventDefault(); $("loginMsg").textContent = "";
  try { const u = await api("POST", "/api/login", { email: $("email").value, password: $("password").value }); $("password").value = ""; show(u); }
  catch (err) { $("loginMsg").textContent = err.message; }
});
$("logout").addEventListener("click", async () => { try { await api("POST", "/api/logout", {}); } finally { show(null); } });
api("GET", "/api/me").then(show, () => show(null));
