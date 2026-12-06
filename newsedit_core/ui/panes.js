/* Two panes for the Automatic cut form (V7.7).
   Left box: the list of options for the chosen cut type, each with one line of help, its current value and a Recommended button.
   Right box: the setting of the option you picked, with what it means.
   The inputs are the SAME elements the screen already uses (same ids), only moved into the right box, so app.js is not changed:
   every change is passed on with real input/change events. */
(function () {
  "use strict";
  var form = document.getElementById("autoForm");
  if (!form) return;
  var $ = function (id) { return document.getElementById(id); };
  var mode = function () { return $("amode").value; };
  var DUR = { breaking: 30, package: 60, feature: 120 };
  var PALETTE = ["#35d0ff", "#a77bff", "#ff9a3c", "#ff5fa2", "#3ddc97", "#ffd23f", "#5b8cff", "#ff6b6b"];

  /* every option: the element it is, a short help line, the definition, and its recommended value (v) with the words for it (t) */
  var OPTS = [
    { id: "aclips", title: "Clips", help: "Which clips go into the cut.",
      def: "Tick the clips to use, in the order listed. For an interview the first one is the reference camera. Add clips under Media first.",
      rec: function () { return { all: true, t: "every clip in the list ticked" }; } },
    { id: "aname", title: "Name on air", help: "Title of the finished video.",
      def: "The name of the cut and of the output file. Letters, numbers, space, dot, dash and underscore. Empty means the first clip's name is used.",
      rec: function () { return { v: "", t: "empty: use the first clip's name" }; } },
    { id: "adest", title: "Goes to", help: "How the sound is laid out for playout.",
      def: "PCR keeps the left and right sound apart (stereo). MCR mixes everything to one mono track.",
      rec: function () { return { v: "pcr", t: "PCR: stereo, left and right unmixed" }; } },
    { id: "adur", title: "Length", help: "How long the video should be.",
      def: "The length to cut to, in seconds or minutes:seconds (1 second to 1 hour). Auto Shots and Story Order need it. For an interview, empty means everything the cameras and the sound cover.",
      rec: function () { var d = mode() === "interview" ? "" : String(DUR[$("apreset").value] || 60); return { v: d, t: d ? d + " seconds (the " + $("apreset").selectedOptions[0].textContent.split(" (")[0] + " length)" : "empty: the whole interview" }; } },
    { id: "aoutput", title: "Result", help: "A timeline to finish, or a finished video.",
      def: "Final Cut Pro timeline: writes a timeline file for the editor to finish, with nothing rendered. Render: makes the finished video and puts it in the playout folder; there is no timeline and no original layer.",
      rec: function () { return { v: "timeline", t: "Final Cut Pro timeline" }; } },
    { id: "aref", title: "Original layer", help: "Keep the untouched original under every edited piece.",
      def: "Timeline only. Puts the untouched original under every edited piece on its own layer: same clip, same moment, same length, sound muted. The edited piece is the top layer, and the original moves with it when the editor trims.",
      rec: function () { return { v: true, t: "On: edited layer and original layer" }; } },
    { id: "avar", title: "Vary shot sizes", help: "Avoid several close-ups in a row.",
      def: "Stops the cut from using several close-ups or several mediums one after the other. Needs the optional scikit-image package.",
      rec: function () { return { v: true, t: "On" }; } },
    { id: "amem", title: "Editor memory", help: "Use what editors marked right or wrong.",
      def: "Uses what editors marked right or wrong before, on the same footage only. Wrong parts are pushed back, never banned.",
      rec: function () { return { v: true, t: "On" }; } },
    { id: "abuf", title: "Extra 10 seconds", help: "Add spare length to trim later.",
      def: "Adds 10 seconds to the cut so the editor has spare picture to trim from. Off gives exactly the length asked.",
      rec: function () { return { v: false, t: "Off: exact length" }; } },
    { id: "aqual", title: "Quality check", help: "Skip dark, blown-out or blurred shots?",
      def: "Every shot is measured for brightness and sharpness. Use all shots keeps everything. Skip leaves out the shots that fail, but only when there is enough good material to fill the length.",
      rec: function () { return { v: mode() === "auto" ? "skip" : "use", t: mode() === "auto" ? "Skip bad shots" : "Use all shots" }; } },
    { id: "astrat", title: "Selection", help: "How shots are picked.",
      def: "Scored picks shots by measured quality, variety and continuity, with the same result every time. V5.4 original is the older seeded random mix, only for repeating an old cut.",
      rec: function () { return { v: "scored", t: "Scored" }; } },
    { id: "astory", title: "Story", help: "What the story is about, in words.",
      def: "A few words about the story. They help Auto Shots favour the right pictures. Optional.",
      rec: function () { return { v: "", t: "empty" }; } },
    { id: "anotes", title: "What is in each clip", help: "One line per clip.",
      def: "Tell Auto Shots what is in a clip, one line per clip: clipname=what you see or hear. Optional.",
      rec: function () { return { v: "", t: "empty" }; } },
    { id: "aprot", title: "Protect parts", help: "Parts that must stay in the cut.",
      def: "Parts of a clip that must not be cut away. One per line in the form: clip name = IN-OUT. Leave the box EMPTY if you do not need it: a line that is not in that form stops the plan.",
      rec: function () { return { v: "", t: "empty: nothing protected" }; } },
    { id: "astmt", only: "auto", title: "Key statement", help: "One statement to end the story on (Auto Shots).",
      def: "ONE line: clip name = IN-OUT. Picture first, then the statement, ending on a sentence end. Under 30 seconds the statement is ignored (picture only). Optional.",
      rec: function () { return { v: "", t: "empty" }; } },
    { id: "astmtends", only: "auto", title: "Sentence ends", help: "Where the statement's sentences end.",
      def: "Seconds in the clip where sentences of the statement end, from the brief. Optional.",
      rec: function () { return { v: "", t: "empty" }; } },
    { id: "astmtover", only: "auto", title: "Accept longer end", help: "Allow a longer sentence end.",
      def: "Accept the longer sentence end if the job note offers one, even when it is more than the length asked.",
      rec: function () { return { v: false, t: "Off" }; } },
    { id: "awide", title: "Wide camera", help: "Which clip is the wide shot.",
      def: "The number of the wide camera in the clip list. The wide camera's microphone is never used to decide who is speaking.",
      rec: function () { return { v: "0", t: "the first clip" }; } },
    { id: "arec", title: "Sound recorder", help: "A separate sound clip (optional).",
      def: "A separate audio recording to use for the sound of the interview. Leave it as the picture's own sound if the cameras recorded the sound.",
      rec: function () { return { v: "", t: "the picture's own sound" }; } },
    { id: "apat", title: "Pattern", help: "A fixed cutting pattern (optional).",
      def: "Empty means the cut follows the loudest microphone. Or give camera:seconds pairs, with W for the wide camera, for example 1:6, W:4, 2:5.",
      rec: function () { return { v: "", t: "empty: follow the loudest mic" }; } },
    { id: "awideevery", title: "Wide shot every", help: "Show the wide shot regularly (seconds).",
      def: "How often, in seconds, the cut goes back to the wide shot so the viewer sees everybody. 0 turns it off.",
      rec: function () { return { v: "20", t: "20 seconds" }; } },
    { id: "awidelen", title: "Wide shot length", help: "How long each wide shot stays.",
      def: "The length, in seconds, of each wide shot added by Wide shot every.",
      rec: function () { return { v: "4", t: "4 seconds" }; } },
    { id: "atighten", title: "Tighten long pauses", help: "Shorten silences in speech.",
      def: "Long pauses between words are shortened. Gentle, Standard and Tight set how long a pause may be before it is cut down. Every change is listed in the preview.",
      rec: function () { return { v: "standard", t: "Standard" }; } },
    { id: "afillers", title: "Remove filler words", help: "Take out um and uh.",
      def: "Removes filler words such as um and uh. Needs the speech model, and every removal is listed in the preview.",
      rec: function () { return { v: false, t: "Off" }; } },
    { id: "ainsync", title: "Cameras started together", help: "Skip the audio match.",
      def: "Switch on only when all cameras were started at the same moment. ClipPilot then skips matching their sound to line them up.",
      rec: function () { return { v: false, t: "Off: match the audio" }; } },
    { id: "aaccept", title: "Cut when sound cannot match", help: "Continue if a camera cannot be lined up.",
      def: "If the sound of a camera cannot be matched to the others, ClipPilot stops by default. Switch on to cut anyway, and check the result carefully.",
      rec: function () { return { v: false, t: "Off: stop and tell me" }; } },
    { id: "awords", title: "Speech timing", help: "Move doubtful cuts between words.",
      def: "When a camera switch can only fall during speech, a small local speech model finds the gap between words and moves the cut there. Slower, and needs the speech model.",
      rec: function () { return { v: true, t: "On" }; } }
  ];

  var byId = {}, SEL = "aclips", queued = false;
  OPTS.forEach(function (o, i) {
    o.el = $(o.id);
    if (!o.el) return;
    o.row = o.id === "aclips" ? o.el : o.el.closest("label");
    o.color = PALETTE[i % PALETTE.length];
    byId[o.id] = o;
  });
  OPTS = OPTS.filter(function (o) { return o.el && o.row; });

  /* ---- build the two boxes and move the real inputs into the right one ---- */
  var wrap = document.createElement("div"); wrap.id = "paneWrap";
  var left = document.createElement("aside"); left.id = "optBox"; left.className = "pbox";
  var lh = document.createElement("h3"); lh.className = "phead";
  var lt = document.createElement("span"); lt.id = "optTitle"; lt.textContent = "Options";
  var allBtn = document.createElement("button"); allBtn.type = "button"; allBtn.className = "allrec"; allBtn.textContent = "\u2605 Use recommended settings";
  allBtn.addEventListener("click", function () { $("arecBtn").click(); });
  lh.append(lt, allBtn);
  var list = document.createElement("div"); list.id = "optList"; list.className = "pscroll";
  var rr = $("recRow");
  if (rr) { rr.classList.add("inleft"); left.append(lh, rr, list); } else left.append(lh, list);
  var right = document.createElement("section"); right.id = "optRight"; right.className = "pbox";
  var rh = document.createElement("h3"); rh.className = "phead"; rh.textContent = "Setting and meaning";
  var head = document.createElement("div"); head.id = "optHead";
  var body = document.createElement("div"); body.id = "optBody"; body.className = "pscroll";
  var foot = document.createElement("div"); foot.id = "optFoot";
  right.append(rh, head, body, foot);
  wrap.append(left, right);
  var anchor = $("aclips");
  anchor.parentNode.insertBefore(wrap, anchor);
  var adv = $("adv");
  var order = [$("aclips"), $("aname").closest("label"), $("adestRow"), $("adurRow"), $("aoutRow"), $("aiv")];
  if (adv) Array.prototype.forEach.call(Array.prototype.slice.call(adv.children), function (c) { if (c.tagName !== "SUMMARY") order.push(c); });
  order.forEach(function (n) { if (n) body.appendChild(n); });
  if (adv) adv.hidden = true;                                      // its options now live in the list
  OPTS.forEach(function (o) { o.row.classList.add("opt"); });
  form.classList.add("panes");

  /* ---- helpers ---- */
  function visible(o) { return (!o.only || o.only === mode()) && !o.row.hidden && !o.row.closest("[hidden]"); }
  function fire(el) {
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }
  function getVal(o) {
    var el = o.el;
    if (o.id === "aclips") { var all = el.querySelectorAll("input[type=checkbox]"); return { n: el.querySelectorAll("input:checked").length, of: all.length }; }
    return el.type === "checkbox" ? el.checked : el.value;
  }
  function summary(o) {
    var el = o.el, v = getVal(o);
    if (o.id === "aclips") return v.of ? v.n + " of " + v.of + " clips ticked" : "No clips yet: add them under Media";
    if (el.type === "checkbox") return v ? "On" : "Off";
    if (el.tagName === "SELECT") { var s = el.selectedOptions[0]; return s ? s.textContent.split(/[:(]| when /)[0].trim() : ""; }
    var line = String(v).split(/\r?\n/).filter(function (x) { return x.trim(); });
    return line.length ? (line.length > 1 ? line.length + " lines: " : "") + line[0] : "Not set";
  }
  function isRec(o) {
    var r = o.rec(), v = getVal(o);
    if (r.all) return v.of > 0 && v.n === v.of;
    return el_eq(o, v, r.v);
  }
  function el_eq(o, v, r) {
    if (o.el.type === "checkbox") return !!v === !!r;
    return String(v).trim() === String(r).trim();
  }
  function setRec(o) {
    var r = o.rec(), el = o.el;
    if (r.all) {
      Array.prototype.forEach.call(el.querySelectorAll("input[type=checkbox]"), function (b) { if (!b.checked) { b.checked = true; fire(b); } });
      return;
    }
    if (el.type === "checkbox") el.checked = !!r.v;
    else {
      if (el.tagName === "SELECT" && !Array.prototype.some.call(el.options, function (op) { return op.value === String(r.v); })) return;
      el.value = String(r.v);
    }
    fire(el);
  }
  function protectProblem() {
    var el = $("aprot"); if (!el) return "";
    var bad = String(el.value || "").split(/\r?\n/).map(function (x) { return x.trim(); }).filter(function (x) {
      if (!x) return false;
      var i = x.indexOf("="); return i < 1 || !x.slice(i + 1).trim();
    });
    return bad.length ? bad[0] : "";
  }

  /* ---- draw ---- */
  function paint(el, color) { el.style.setProperty("--oc", color); }
  function drawList() {
    var shown = OPTS.filter(visible);
    if (!shown.some(function (o) { return o.id === SEL; })) SEL = shown.length ? shown[0].id : SEL;
    list.textContent = "";
    var m = $("amode").selectedOptions[0];
    $("optTitle").textContent = (m ? m.textContent.split(":")[0] : "Options") + " options (" + shown.length + ")";
    shown.forEach(function (o) {
      var it = document.createElement("div"); it.className = "opt2" + (o.id === SEL ? " sel" : ""); it.tabIndex = 0; it.setAttribute("role", "button"); it.dataset.k = o.id; paint(it, o.color);
      var bar = document.createElement("i"); bar.className = "bar";
      var mid = document.createElement("div");
      var nm = document.createElement("div"); nm.className = "nm"; nm.textContent = o.title;
      var warn = o.id === "aprot" && protectProblem();
      if (warn) { var t = document.createElement("span"); t.className = "tag bad"; t.textContent = "fix"; nm.append(" ", t); }
      else if (isRec(o)) { var g = document.createElement("span"); g.className = "tag ok"; g.textContent = "recommended"; nm.append(" ", g); }
      var h = document.createElement("div"); h.className = "help"; h.textContent = o.help;
      var c = document.createElement("div"); c.className = "cur" + (warn ? " bad" : ""); c.textContent = warn ? "Not in the form clip = IN-OUT" : summary(o);
      mid.append(nm, h, c);
      var rb = document.createElement("button"); rb.type = "button"; rb.className = "recBtn2"; rb.textContent = "Recommended"; rb.dataset.rec = o.id;
      it.append(bar, mid, rb); list.appendChild(it);
    });
  }
  function drawRight() {
    var o = byId[SEL]; if (!o) return;
    OPTS.forEach(function (x) { x.row.classList.toggle("sel", x.id === SEL); });
    paint(right, o.color);
    head.textContent = "";
    var h = document.createElement("h4"); h.textContent = o.title;
    var p = document.createElement("p"); p.className = "tagline"; p.textContent = o.help;
    var d = document.createElement("div"); d.className = "pdef";
    var b = document.createElement("b"); b.textContent = "What it means";
    d.append(b, document.createTextNode(o.def));
    head.append(h, p, d);
    var prob = o.id === "aprot" ? protectProblem() : "";
    if (prob) { var w = document.createElement("p"); w.className = "pwarn"; w.textContent = "This line will stop the plan: \u201c" + prob + "\u201d. Write it as  clip name = IN-OUT, or clear the box."; head.appendChild(w); }
    foot.textContent = "";
    var r = o.rec(), row = document.createElement("div"); row.className = "precrow";
    var t = document.createElement("div"); t.className = "t";
    t.append("Recommended: "); var bb = document.createElement("b"); bb.textContent = r.t; t.appendChild(bb);
    var rb = document.createElement("button"); rb.type = "button"; rb.className = "recBtn2"; rb.dataset.rec = o.id; rb.textContent = "Use recommended";
    row.append(t, rb); foot.appendChild(row);
  }
  function refresh() { queued = false; drawList(); drawRight(); }
  function schedule() { if (!queued) { queued = true; requestAnimationFrame(refresh); } }

  function pick(id) { SEL = id; refresh(); }
  list.addEventListener("click", function (e) {
    var rb = e.target.closest("[data-rec]");
    if (rb) { e.stopPropagation(); SEL = rb.dataset.rec; setRec(byId[SEL]); schedule(); return; }
    var it = e.target.closest(".opt2"); if (it) pick(it.dataset.k);
  });
  list.addEventListener("keydown", function (e) {
    if (e.key !== "Enter" && e.key !== " ") return;
    var it = e.target.closest(".opt2"); if (it && e.target === it) { e.preventDefault(); pick(it.dataset.k); }
  });
  foot.addEventListener("click", function (e) {
    var rb = e.target.closest("[data-rec]"); if (rb) { setRec(byId[rb.dataset.rec]); schedule(); }
  });
  ["input", "change", "click"].forEach(function (ev) { form.addEventListener(ev, function (e) { if (!e.target.closest("#optList,#optFoot")) schedule(); }); });
  var OWN = "#optList,#optHead,#optFoot,.phead";               // what this script draws itself: never a reason to draw again
  new MutationObserver(function (recs) {
    for (var i = 0; i < recs.length; i++) {
      var t = recs[i].target, el = t.nodeType === 1 ? t : t.parentElement;
      if (!el || !el.closest(OWN)) { schedule(); return; }
    }
  }).observe(form, { subtree: true, childList: true, attributes: true, attributeFilter: ["hidden"] });
  refresh();
})();
