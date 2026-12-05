/* ============ what each edit type is, and every option with its definition and recommended value ============ */
var MODES = {
  auto:        {label:"Auto Shots",  color:"#35d0ff", tag:"Adaptive, quality-checked, no repeats"},
  interview:   {label:"Interview",   color:"#a77bff", tag:"Multicam: audio-follow or pattern"},
  block:       {label:"One Block",   color:"#ff9a3c", tag:"Every shot at full length"},
  story_order: {label:"Story Order", color:"#ff5fa2", tag:"Shots in sequence, trimmed to fit"}
};
var QUALITY = [
  {v:"use",  label:"Use all shots", desc:"Every shot is used, even dark, blown-out or blurred ones. Choose this when you know the material is all you have."},
  {v:"skip", label:"Skip bad shots", desc:"Dark, blown-out or blurred shots are left out, but only when there is enough good material to fill the length."}
];
/* modes: which edit types show the option.  rec(mode): the recommended value for that edit type; undefined = nothing to recommend */
var FIELDS = [
  {id:"clips", name:"Clips", color:"#35d0ff", type:"text-area", modes:["auto","interview","block","story_order"], required:true,
   help:"The video files to cut.",
   def:"The full path of every clip, one per line. For Interview the first clip is the reference camera. For the other types, the order here is the order of the cut.",
   ex:"/Volumes/Media/harbour1.mp4", ph:"/Volumes/Media/harbour1.mp4\n/Volumes/Media/harbour2.mp4", noRec:true},
  {id:"name", name:"Name on air", color:"#5b8cff", type:"text", modes:["auto","interview","block","story_order"],
   help:"Title of the finished video.",
   def:"The name of the cut and of the output file. Letters, numbers, space, dot, dash and underscore only. Leave it empty and the name of the first clip is used.",
   ex:"Flood-pkg", ph:"from the first clip", rec:function(){return ""}, recText:"empty: use the first clip's name"},
  {id:"dur", name:"Length", color:"#a77bff", type:"text", modes:["auto","interview","story_order"],
   help:"How long the video should be.",
   def:"The length to cut to, in seconds or minutes:seconds. Auto Shots and Story Order need it. For Interview it is optional: empty means everything the cameras and the sound cover.",
   ex:"<code>60</code> or <code>1:30</code> (1 second to 1 hour)", ph:"60 or 1:30",
   rec:function(m){return m==="interview"?"":"60"}, recText:function(m){return m==="interview"?"empty: the whole interview":"60 seconds (the Package length)"}},
  {id:"output", name:"Result", color:"#35d0ff", type:"choice", modes:["auto","interview","block","story_order"],
   choices:[
     {v:"timeline", label:"Final Cut Pro timeline", desc:"Writes a timeline file (.fcpxml) for the editor to finish in Final Cut Pro. Nothing is rendered."},
     {v:"render",   label:"Rendered video to playout", desc:"Renders the finished video and puts it in the playout folder. There is no timeline, so no original layer."}],
   help:"A timeline to finish, or a finished video.",
   def:"What ClipPilot makes from the plan. Choose the timeline when an editor will finish the story: the timeline can carry both the edited copy and the untouched original.",
   rec:function(){return "timeline"}, recText:"Final Cut Pro timeline"},
  {id:"ref_layer", name:"Original layer", color:"#3ddc97", type:"toggle", modes:["auto","interview","block","story_order"],
   help:"Keep the untouched original under every edited piece.",
   def:"Timeline only. Puts the untouched original under <b>every</b> edited piece, on its own layer: same clip, same moment, same length, sound muted. The edited piece is the top layer. Because the original is connected to its piece, it moves with the piece when the editor trims it. Switch the top clip off to compare edited and original.",
   onText:"On: edited layer and original layer", offText:"Off: edited layer only", rec:function(){return true}, recText:"On: edited and original layers"},
  {id:"buffer", name:"Extra 10 seconds", color:"#ff5fa2", type:"toggle", modes:["auto","story_order"],
   help:"Add spare length to trim later.",
   def:"Adds 10 seconds to the cut so the editor has spare picture to trim from. Off gives exactly the length you asked for.",
   onText:"Add 10 seconds of buffer", offText:"Exact length", rec:function(){return false}, recText:"Off: exact length"},
  {id:"quality", name:"Quality check", color:"#ff9a3c", type:"choice", choices:QUALITY, modes:["auto","block","story_order"],
   help:"Skip dark, blown-out or blurred shots?",
   def:"Every shot is measured for brightness and sharpness. This decides what happens to the shots that fail. The measurement is the same every time.",
   rec:function(m){return m==="auto"?"skip":"use"}, recText:function(m){return m==="auto"?"Skip bad shots":"Use all shots"}},
  {id:"strategy", name:"Selection", color:"#ffd23f", type:"choice", modes:["auto"],
   choices:[
     {v:"scored", label:"Scored", desc:"Shots are picked by measured quality, variety and continuity. The same clips always give the same result."},
     {v:"v54",    label:"V5.4 original", desc:"The older seeded random mix. Use it only to repeat a cut made with version 5.4."}],
   help:"How shots are picked.",
   def:"The method that chooses which shots go into the cut.",
   rec:function(){return "scored"}, recText:"Scored"},
  {id:"story", name:"Story", color:"#3ddc97", type:"text-area", modes:["auto"],
   help:"What the story is about, in words.",
   def:"A few words about the story. They help Auto Shots favour the right pictures. Optional.",
   ex:"Fire at the harbour warehouse, firefighters, evacuated workers", ph:"Fire at the harbour warehouse, firefighters, evacuated workers", small:true,
   rec:function(){return ""}, recText:"empty: no story text"},
  {id:"notes", name:"What is in each clip", color:"#35d0ff", type:"text-area", modes:["auto"],
   help:"One line per clip.",
   def:"Tell Auto Shots what you see or hear in a clip. One line per clip in the form <code>clipname=description</code>. Optional.",
   ex:"harbour1=flames, firefighters at the warehouse", ph:"harbour1=flames, firefighters at the warehouse", small:true,
   rec:function(){return ""}, recText:"empty"},
  {id:"protect", name:"Protect parts", color:"#ff5fa2", type:"text-area", modes:["auto","block","story_order"],
   help:"Parts that must stay in the cut.",
   def:"Parts of a clip that must not be cut away. One per line: <code>clipname = IN-OUT</code>. Optional.",
   ex:"Flood = 00:00:10:00-00:00:25:00", ph:"Flood = 00:00:10:00-00:00:25:00", small:true,
   rec:function(){return ""}, recText:"empty: nothing protected"},
  {id:"recorder", name:"Sound recorder", color:"#ff9a3c", type:"text", modes:["interview"],
   help:"A separate sound clip (optional).",
   def:"The full path of a separate audio recording to use for the sound of the interview. Leave it empty if the cameras recorded the sound.",
   ph:"/Volumes/Media/recorder.wav", rec:function(){return ""}, recText:"empty: use the camera sound"},
  {id:"wide", name:"Wide camera", color:"#ffd23f", type:"number", min:1, max:8, modes:["interview"],
   help:"Which clip is the wide shot.",
   def:"The number of the wide camera in the clip list: 1 is the first clip, 2 the second. The wide camera's microphone is never used to decide who is speaking.",
   rec:function(){return 1}, recText:"1 (the first clip)"},
  {id:"pattern", name:"Pattern", color:"#a77bff", type:"text", modes:["interview"],
   help:"A fixed cutting pattern (optional).",
   def:"Leave it empty and the cut follows the loudest microphone. Or give your own pattern as camera:seconds pairs, with W for the wide camera.",
   ex:"<code>1:6, W:4, 2:5</code>", ph:"1:6, W:4, 2:5", rec:function(){return ""}, recText:"empty: follow the loudest mic"},
  {id:"wideevery", name:"Wide shot every", color:"#5b8cff", type:"number", min:0, max:600, modes:["interview"],
   help:"Show the wide shot regularly (seconds).",
   def:"How often, in seconds, the cut goes back to the wide shot so the viewer sees everybody. 0 turns it off.",
   rec:function(){return 20}, recText:"20 seconds"},
  {id:"widelen", name:"Wide shot length", color:"#3ddc97", type:"number", min:1, max:60, modes:["interview"],
   help:"How long each wide shot stays (seconds).",
   def:"The length, in seconds, of each wide shot that is added by <b>Wide shot every</b>.",
   rec:function(){return 4}, recText:"4 seconds"},
  {id:"insync", name:"Cameras started together", color:"#ff5fa2", type:"toggle", modes:["interview"],
   help:"Skip the audio match.",
   def:"Switch on only when all cameras were started at the same moment. ClipPilot then skips matching their sound to line them up.",
   onText:"Yes: skip the audio match", offText:"No: match the audio", rec:function(){return false}, recText:"Off: match the audio"},
  {id:"accept", name:"Cut when sound cannot match", color:"#ff6b6b", type:"toggle", modes:["interview"],
   help:"Continue if a camera cannot be lined up.",
   def:"If the sound of a camera cannot be matched to the others, ClipPilot stops by default. Switch on to cut anyway; check the result carefully.",
   onText:"Yes: cut anyway", offText:"No: stop and tell me", rec:function(){return false}, recText:"Off: stop and tell me"},
  {id:"words", name:"Speech timing", color:"#35d0ff", type:"toggle", modes:["interview"],
   help:"Move doubtful cuts between words.",
   def:"When a camera switch can only fall during speech, a small local speech model finds the gap between words and moves the cut there. Slower, and it needs the speech model installed.",
   onText:"On: use speech timing", offText:"Off", rec:function(){return true}, recText:"On"}
];

/* ============ state ============ */
var MODE = "auto", SEL = "clips", V = {};
var FLOW = {modeChosen:false, rec:false, previewed:false, checked:false, queued:false, sent:false, finished:false};
var $ = function(id){return document.getElementById(id)};
function fieldsFor(m){return FIELDS.filter(function(f){return f.modes.indexOf(m)>=0})}
function getF(id){return FIELDS.filter(function(f){return f.id===id})[0]}
function recOf(f){return f.rec?f.rec(MODE):undefined}
function recTextOf(f){return typeof f.recText==="function"?f.recText(MODE):f.recText}
FIELDS.forEach(function(f){V[f.id]=(f.type==="toggle")?false:(f.type==="number"?"":"")});
(function seed(){ // start every edit type with its recommended settings
  FIELDS.forEach(function(f){ if(f.rec){ var m=f.modes[0]; V[f.id]=f.rec(m);} });
})();
function esc(s){return String(s).replace(/[&<>"]/g,function(c){return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]})}

/* ============ validation and output (same rules as the command line) ============ */
function lines(s){return String(s||"").split(/\r?\n/).map(function(x){return x.trim()}).filter(Boolean)}
function q(s){return "'"+String(s).replace(/'/g,"'\\''")+"'"}
function dur(s){s=String(s||"").trim();if(!s)return null;var m=s.match(/^(\d+):(\d{1,2})$/);if(m)return +m[1]*60+ +m[2];m=s.match(/^(\d+(?:\.\d+)?)\s*s?$/);return m?+m[1]:NaN}
function stem(p){var b=p.replace(/\\/g,"/").split("/").pop();return b.replace(/\.[^.]+$/,"")}
function values(){var v={};Object.keys(V).forEach(function(k){v[k]=V[k]});v.clips=lines(V.clips);v.dur=String(V.dur||"").trim();v.name=String(V.name||"").trim();return v}
function check(v){
  var e=[];
  if(!v.clips.length)e.push("Clips: add at least one clip path");
  if(MODE==="interview"&&v.clips.length<2)e.push("Clips: an interview needs at least 2 camera clips");
  if(v.dur!==""){var d=dur(v.dur);if(isNaN(d)||d<1||d>3600)e.push("Length: 1 second to 1 hour (for example 50 or 1:30)")}
  else if(MODE==="auto"||MODE==="story_order")e.push("Length: give the length to cut to");
  if(v.name&&!/^[A-Za-z0-9 ._-]+$/.test(v.name))e.push("Name on air: letters, numbers, space, dot, dash and underscore only");
  if(MODE==="interview"){
    var w=+v.wide;if(!(w>=1&&w<=v.clips.length))e.push("Wide camera: between 1 and "+Math.max(v.clips.length,1));
    [["wideevery","Wide shot every"],["widelen","Wide shot length"]].forEach(function(p){var x=+v[p[0]];if(v[p[0]]===""||isNaN(x)||x<0||x>600)e.push(p[1]+": 0 to 600")});
    if(+v.wideevery&&!(+v.widelen>=1&&+v.widelen<=60))e.push("Wide shot length: 1 to 60 seconds");
  }
  return e}
function buildCmd(v){
  var name=v.name||stem(v.clips[0]||"programme"),files=v.clips.map(q).join(" "),a=[];
  if(MODE==="interview"){
    a=["python3 -m newsedit_core interview",files];
    if(v.recorder)a.push("--recorder "+q(v.recorder));
    a.push("--wide "+(+v.wide));
    if(v.pattern)a.push("--pattern "+q(v.pattern));
    if(v.insync)a.push("--insync");
    if(v.accept)a.push("--accept-sync");
    if(v.dur)a.push("--dur "+q(v.dur));
    a.push("--wide-every "+(+v.wideevery||0),"--wide-len "+(+v.widelen||4));
  }else{
    a=["python3 -m newsedit_core autocut",files,"--mode "+MODE];
    if(MODE!=="block"&&v.dur)a.push("--dur "+q(v.dur));
    if(v.buffer&&MODE!=="block")a.push("--buffer");
    if(MODE==="auto"){a.push("--strategy "+(v.strategy||"scored"));
      if(v.story)a.push("--story-text "+q(String(v.story).replace(/\s+/g," ").trim()));
      lines(v.notes).forEach(function(n){a.push("--note "+q(n))})}
    a.push("--quality "+(v.quality||"use"));
    lines(v.protect).forEach(function(n){a.push("--keep "+q(n.replace(/\s*=\s*/,"=")))});
  }
  a.push("--title "+q(name),"--out edl.json");
  var last=(v.output==="render")?"python3 -m newsedit_core render edl.json "+q(name+".mp4")
    :"python3 -m newsedit_core fcpxml edl.json "+q(name+".fcpxml")+(v.ref_layer?" --original-layer":"");
  return a.join(" ")+"\n"+last}
function buildJson(v){
  var name=v.name||stem(v.clips[0]||"programme"),o={mode:MODE,clips:v.clips,name:name,output:v.output||"timeline"};
  if(o.output==="timeline")o.ref_layer=!!v.ref_layer;
  if(v.dur&&MODE!=="block")o.dur=v.dur;
  if(MODE==="interview"){
    if(v.recorder)o.recorder=v.recorder;
    o.wide=(+v.wide)-1;o.pattern=v.pattern||"";o.insync=!!v.insync;o.accept_sync=!!v.accept;
    o.wide_every=+v.wideevery||0;o.wide_len=+v.widelen||4;o.words=!!v.words;
  }else{
    o.quality=v.quality||"use";if(MODE!=="block")o.buffer=!!v.buffer;
    o.protect=lines(v.protect).join("\n");
    if(MODE==="auto"){o.strategy=v.strategy||"scored";o.story_text=String(v.story||"").trim();o.clip_notes=lines(v.notes).join("\n")}
  }
  return JSON.stringify(o,null,2)}

/* ============ drawing ============ */
function isRec(f){var r=recOf(f);return r!==undefined&&String(V[f.id])===String(r)}
function summary(f){
  var x=V[f.id];
  if(f.type==="toggle")return x?f.onText:f.offText;
  if(f.type==="choice"){var c=f.choices.filter(function(c){return c.v===x})[0];return c?c.label:""}
  if(f.type==="text-area"){var n=lines(x).length;return n?n+(n===1?" line":" lines")+": "+lines(x)[0]:""}
  return String(x||"");
}
function paint(){ // colours are set through the CSS object model (the page's security policy refuses inline style attributes)
  Array.prototype.forEach.call(document.querySelectorAll("[data-c]"),function(el){el.style.setProperty("--oc",el.getAttribute("data-c"))});
  Array.prototype.forEach.call(document.querySelectorAll("[data-mc]"),function(el){el.style.setProperty("--mc",el.getAttribute("data-mc"))});
}
function drawModes(){
  var h="";Object.keys(MODES).forEach(function(k){h+='<button type="button" class="modeBtn'+(k===MODE?' on':'')+'" data-m="'+k+'" data-mc="'+MODES[k].color+'">'+MODES[k].label+'</button>'});
  $("modes").innerHTML=h;paint();
}
function drawList(){
  var fs=fieldsFor(MODE),h="";
  $("leftTitle").textContent=MODES[MODE].label+" options ("+fs.length+")";
  fs.forEach(function(f){
    var sm=summary(f),missing=f.required&&!lines(V[f.id]).length,rec=isRec(f);
    h+='<div class="opt'+(f.id===SEL?' sel':'')+'" data-id="'+f.id+'" data-c="'+f.color+'" tabindex="0" role="button">'+
       '<div class="bar"></div><div><div class="nm">'+esc(f.name)+(f.required?' <span class="tag req">required</span>':'')+(rec?' <span class="tag ok">recommended</span>':'')+'</div>'+
       '<div class="help">'+esc(f.help)+'</div>'+
       '<div class="cur'+(missing?' req':'')+'">'+(missing?'Not filled in yet':(sm?esc(sm):'Not set'))+'</div></div>'+
       '<button type="button" class="recBtn" data-rec="'+f.id+'"'+(f.noRec?' disabled':'')+'>'+(f.noRec?'Yours':'Recommended')+'</button></div>';
  });
  $("list").innerHTML=h;paint();
}
function drawRight(){
  var f=getF(SEL);if(!f||f.modes.indexOf(MODE)<0){f=fieldsFor(MODE)[0];SEL=f.id}
  var root=document.documentElement;root.style.setProperty("--oc",f.color);
  $("rightScroll").style.setProperty("--oc",f.color);$("outBox").style.setProperty("--oc",f.color);
  $("det").style.setProperty("--oc",f.color);$("ctl").style.setProperty("--oc",f.color);
  $("det").innerHTML='<h3>'+esc(f.name)+'</h3><p class="tagline">'+esc(MODES[MODE].label)+' &middot; '+esc(f.help)+'</p>'+
    '<div class="def"><b>What it means</b>'+f.def+'</div>';
  var h="",x=V[f.id];
  if(f.type==="text-area")h='<label class="lbl" for="in">'+esc(f.name)+'</label><textarea id="in" rows="'+(f.small?4:7)+'" spellcheck="false" placeholder="'+esc(f.ph||"")+'">'+esc(x)+'</textarea>';
  else if(f.type==="text")h='<label class="lbl" for="in">'+esc(f.name)+'</label><input id="in" type="text" spellcheck="false" value="'+esc(x)+'" placeholder="'+esc(f.ph||"")+'">';
  else if(f.type==="number")h='<label class="lbl" for="in">'+esc(f.name)+'</label><input id="in" type="number" min="'+f.min+'" max="'+f.max+'" value="'+esc(x)+'">';
  else if(f.type==="toggle")h='<label class="lbl">'+esc(f.name)+'</label><div class="switch'+(x?' on':'')+'" id="sw" tabindex="0" role="switch" aria-checked="'+(x?'true':'false')+'"><span class="trk"></span><span class="st">'+esc(x?f.onText:f.offText)+'</span></div>';
  else if(f.type==="choice"){h='<label class="lbl">'+esc(f.name)+'</label><div class="choices">';
    f.choices.forEach(function(c){var r=recOf(f)===c.v;h+='<div class="choice'+(x===c.v?' on':'')+'" data-v="'+c.v+'" tabindex="0" role="radio"><span class="dot"></span><div><b>'+esc(c.label)+(r?' <span class="tag ok">recommended</span>':'')+'</b><span class="d">'+esc(c.desc)+'</span></div></div>'});
    h+='</div>'}
  if(f.ex)h+='<p class="ex">Example: '+(/</.test(f.ex)?f.ex:'<code>'+esc(f.ex)+'</code>')+'</p>';
  if(!f.noRec)h+='<div class="recRow"><div class="t">Recommended for '+esc(MODES[MODE].label)+': <b>'+esc(recTextOf(f))+'</b></div><button type="button" class="recBtn" data-rec="'+f.id+'">Use recommended</button></div>';
  $("ctl").innerHTML=h;
  var inp=$("in");if(inp)inp.oninput=function(){V[f.id]=inp.value;refresh(false)};
  var sw=$("sw");if(sw){var tg=function(){V[f.id]=!V[f.id];drawRight();refresh(false)};sw.onclick=tg;sw.onkeydown=function(e){if(e.key===" "||e.key==="Enter"){e.preventDefault();tg()}}}
  Array.prototype.forEach.call(document.querySelectorAll(".choice"),function(c){var pick=function(){V[f.id]=c.getAttribute("data-v");drawRight();refresh(false)};c.onclick=pick;c.onkeydown=function(e){if(e.key===" "||e.key==="Enter"){e.preventDefault();pick()}}});
}
function drawOut(){
  var v=values(),e=check(v),m=$("msg");
  if(e.length){m.className="msg bad";m.textContent="To finish: "+e.join("; ");$("cmd").textContent="(complete the required settings)";$("json").textContent="(complete the required settings)";$("stat").innerHTML='<span class="bad">'+e.length+' to fix</span>'}
  else{m.className="msg good";m.textContent="All settings are valid. Copy what you need below.";$("cmd").textContent=buildCmd(v);$("json").textContent=buildJson(v);$("stat").innerHTML='<span class="good">Ready</span>'}
}
/* ---- workflow tracker: the same stages as the ClipPilot screen. The first four follow your settings; the rest happen in ClipPilot, tick them here as you go ---- */
function flowStages(){
  var v=values();
  return [
    {label:"Clips chosen", done:v.clips.length>0, hint:"Add the clip paths under Clips."},
    {label:"Cut type picked", done:FLOW.modeChosen, hint:"Pick a cut type at the top: Auto Shots, One Block, Story Order or Interview."},
    {label:"Recommended settings", done:FLOW.rec, hint:"Press \u201cUse all recommended\u201d, or a Recommended button on an option."},
    {label:"Length set", done:MODE==="block"||MODE==="interview"||v.dur!=="", hint:"Type the length, for example 50 or 1:30."},
    {label:"Plan previewed", key:"previewed", hint:"Press \u201cPreview plan\u201d."},
    {label:"Pieces checked (optional)", key:"checked", optional:true, hint:"Press \u201cPreview edited copy\u201d and look at both layers, or skip this."},
    {label:"Added to queue", key:"queued", hint:"Press \u201cSend to timeline\u201d."},
    {label:"Sent", key:"sent", hint:"Press \u201cSend to timeline\u201d."},
    {label:"Finished", key:"finished", hint:"Wait for the job to finish. A timeline is checked for both layers."}
  ].map(function(s){if(s.key)s.done=!!FLOW[s.key];return s});
}
function flowUpdate(){
  var st=flowStages(),next=-1,i,n=0;
  for(i=0;i<st.length;i++){if(!st[i].done&&!st[i].optional){next=i;break}}
  var list=$("flowList");list.textContent="";
  st.forEach(function(x,i){
    var li=document.createElement("li");
    li.className=(x.key?"manual ":"")+(x.done?"done":i===next?"next":"");
    li.textContent=(x.done?"\u2713 ":"")+(i+1)+". "+x.label;
    if(x.key){li.tabIndex=0;li.setAttribute("role","checkbox");li.setAttribute("aria-checked",x.done?"true":"false");li.title="Click to tick or untick";
      li.onclick=function(){FLOW[x.key]=!FLOW[x.key];flowUpdate()};
      li.onkeydown=function(e){if(e.key===" "||e.key==="Enter"){e.preventDefault();FLOW[x.key]=!FLOW[x.key];flowUpdate();}}}
    list.appendChild(li);if(x.done)n++;
  });
  $("flowCount").textContent=n+" of "+st.length+" done";
  $("flowNext").textContent=next<0?"All done.":"NEXT: "+st[next].hint;
}
function flowReset(){
  Object.keys(FLOW).forEach(function(k){FLOW[k]=false});
  V.clips="";V.name="";TOUCHED={};PLAN=null;$("prevBox").hidden=true;$("sentLine").textContent="";actSay("");MODE="auto";applyModeRecs(true);SEL="clips";refresh(true);
}
function refresh(full){if(full)drawModes();drawList();drawOut();if(full)drawRight();flowUpdate();if(PLAN&&!$("prevBox").hidden)drawLanes()}

/* ============ events ============ */
function setRec(id){var f=getF(id),r=recOf(f);if(f.noRec||r===undefined)return;V[id]=r;FLOW.rec=true}
$("modes").onclick=function(e){var b=e.target.closest(".modeBtn");if(!b)return;MODE=b.getAttribute("data-m");FLOW.modeChosen=true;applyModeRecs(false);SEL=fieldsFor(MODE)[0].id;refresh(true)};
function applyModeRecs(force){ // a field that was never touched takes the recommendation of the new edit type
  fieldsFor(MODE).forEach(function(f){if(f.noRec||!f.rec)return;if(force||!TOUCHED[MODE+":"+f.id])V[f.id]=f.rec(MODE)});
}
var TOUCHED={};
document.addEventListener("input",function(){TOUCHED[MODE+":"+SEL]=true});
document.addEventListener("click",function(e){if(e.target.closest(".choice,.switch"))TOUCHED[MODE+":"+SEL]=true},true);
$("list").onclick=function(e){
  var rb=e.target.closest("[data-rec]");
  if(rb){e.stopPropagation();var id=rb.getAttribute("data-rec");setRec(id);TOUCHED[MODE+":"+id]=true;SEL=id;refresh(true);return}
  var o=e.target.closest(".opt");if(o){SEL=o.getAttribute("data-id");drawList();drawRight()}
};
$("list").onkeydown=function(e){if(e.key!=="Enter"&&e.key!==" ")return;var o=e.target.closest(".opt");if(o&&e.target===o){e.preventDefault();SEL=o.getAttribute("data-id");drawList();drawRight()}};
$("ctl").onclick=function(e){var rb=e.target.closest("[data-rec]");if(rb){setRec(rb.getAttribute("data-rec"));TOUCHED[MODE+":"+SEL]=true;drawRight();refresh(false)}};
$("flowReset").onclick=flowReset;
$("allRec").onclick=function(){FLOW.rec=true;fieldsFor(MODE).forEach(function(f){setRec(f.id);TOUCHED[MODE+":"+f.id]=true});refresh(true)};
Array.prototype.forEach.call(document.querySelectorAll("[data-copy]"),function(b){b.onclick=function(){
  var t=$(b.getAttribute("data-copy")).textContent,old=b.textContent;
  var done=function(){b.textContent="Copied";setTimeout(function(){b.textContent=old},1400)};
  if(navigator.clipboard&&window.isSecureContext){navigator.clipboard.writeText(t).then(done,function(){fb(t,done)})}else fb(t,done)}});
function fb(t,done){var ta=document.createElement("textarea");ta.value=t;document.body.appendChild(ta);ta.select();try{document.execCommand("copy");done()}catch(e){}document.body.removeChild(ta)}


/* ============ Preview plan, Preview edited copy, Send to timeline ============
   Inside ClipPilot these call the real planner and the real timeline export.  Opened on its own (no ClipPilot behind it) the page shows a
   SAMPLE layout so you can see how the two layers look; it never pretends to be your footage. */
var PALETTE=["#35d0ff","#a77bff","#ff9a3c","#ff5fa2","#3ddc97","#ffd23f","#5b8cff","#ff6b6b"];
var PLAN=null, BUSY=false;
function sleep(ms){return new Promise(function(r){setTimeout(r,ms)})}
function actSay(t,cls){var m=$("actMsg");m.textContent=t||"";m.className="actMsg"+(cls?" "+cls:"")}
function serverUp(){return fetch("/api/health",{credentials:"same-origin"}).then(function(r){return r.ok}).catch(function(){return false})}
function api(method,path,body){
  var o={method:method,credentials:"same-origin",headers:{}};
  if(body!==undefined){o.headers["Content-Type"]="application/json";o.body=JSON.stringify(body)}
  return fetch(path,o).then(function(r){return r.json().catch(function(){return {}}).then(function(d){
    if(!r.ok){var e=new Error(d.error||("Error "+r.status));e.status=r.status;throw e}return d})});
}
function apiBody(){return JSON.parse(buildJson(values()))}
function readyOrSay(){var e=check(values());if(e.length){actSay("To finish: "+e.join("; "),"bad");return false}return true}
function waitJob(id,onTick){
  return (function loop(){return sleep(1000).then(function(){return api("GET","/api/jobs/"+id)}).then(function(j){
    if(j.state==="done")return j;
    if(j.state==="failed"||j.state==="cancelled")throw new Error("The job "+j.state+": "+(j.error||j.message||""));
    if(onTick)onTick(j);return loop()})})();
}
/* a sample layout from the settings only (no server): clear about being a sample */
function samplePlan(){
  var v=values(),names=v.clips.length?v.clips.map(stem):["clipA","clipB","clipC"],total=dur(v.dur);
  if(!(total>0))total=60;
  var n=Math.max(3,Math.min(10,Math.round(total/6))),w=[],sum=0,i;
  for(i=0;i<n;i++){var x=1+((i*7)%5)*0.35;w.push(x);sum+=x}
  var pieces=[],start={};
  for(i=0;i<n;i++){var s=names[i%names.length],sec=Math.round(total*w[i]/sum*10)/10,st=start[s]||(i*3.5);
    pieces.push({source:s,start:Math.round(st*10)/10,seconds:sec,index:i%names.length});start[s]=st+sec+4}
  return {pieces:pieces,total:pieces.reduce(function(a,p){return a+p.seconds},0),sample:true};
}
function fmt(t){t=Math.round(t*10)/10;return Math.floor(t/60)+":"+(t%60<10?"0":"")+(t%60).toFixed(t%1?1:0)}
function layersWanted(){return V.output==="timeline"&&!!V.ref_layer}
function drawLanes(){
  if(!PLAN)return;
  var box=$("prevBox");if(box.hidden)$("outBox").open=false;box.hidden=false;
  var e=$("laneEdit"),o=$("laneOrig");e.textContent="";o.textContent="";
  o.className="lane orig";e.className="lane";
  var want=layersWanted();
  PLAN.pieces.forEach(function(p,i){
    var pct=(p.seconds/PLAN.total*100)+"%",col=PALETTE[p.index%PALETTE.length];
    var a=document.createElement("div");a.className="pc";a.style.width=pct;a.style.background=col;a.title=(i+1)+". "+p.source+" from "+p.start+" s, "+p.seconds+" s";
    a.textContent=p.seconds/PLAN.total>0.06?String(i+1):"";e.appendChild(a);
    if(want){var b=document.createElement("div");b.className="pc";b.style.width=pct;b.style.backgroundColor=col;
      b.title="ORIG_"+("0"+(i+1)).slice(-2)+"_"+p.source+" from "+p.start+" s, same moment, sound muted";
      b.textContent=p.seconds/PLAN.total>0.06?"orig":"";o.appendChild(b)}
  });
  if(!want){o.className="lane missing";o.textContent="no original layer in this timeline"}
  $("prevNote").textContent=PLAN.sample?"SAMPLE layout from your settings. Inside ClipPilot this shows your real pieces.":"Your real plan: "+PLAN.pieces.length+" piece(s), "+PLAN.total+" s.";
  var c=$("checks");c.textContent="";
  function row(ok,t){var li=document.createElement("li");li.className=ok?"ok":"no";li.textContent=(ok?"\u2713 ":"\u2717 ")+t;c.appendChild(li)}
  row(true,"Edited layer: "+PLAN.pieces.length+" piece(s), "+Math.round(PLAN.total*10)/10+" s");
  if(want)row(true,"Original layer: "+PLAN.pieces.length+" piece(s) under the edited pieces, same moment, sound muted");
  else if(V.output!=="timeline")row(false,"Original layer: not in a rendered video. Set Result to Final Cut Pro timeline.");
  else row(false,"Original layer: switched off. Turn on Original layer to get both layers in the timeline.");
  $("scrub").value=0;scrubTo(0);
}
function scrubTo(v){
  if(!PLAN)return;
  var t=PLAN.total*v/1000,acc=0,k=0,i;
  for(i=0;i<PLAN.pieces.length;i++){if(t<acc+PLAN.pieces[i].seconds||i===PLAN.pieces.length-1){k=i;break}acc+=PLAN.pieces[i].seconds}
  var p=PLAN.pieces[k],into=Math.min(Math.max(t-acc,0),p.seconds),src=Math.round((p.start+into)*10)/10;
  var lanes=$("lanes"),first=lanes.querySelector(".lane"),w=first.clientWidth,off=first.offsetLeft;
  $("playhead").style.left=(off+w*v/1000)+"px";
  $("readout").textContent="Edited copy at "+fmt(t)+": piece "+(k+1)+" of "+PLAN.pieces.length+", "+p.source+" at "+src+" s."+
    (layersWanted()?"  Original layer, same moment: "+p.source+" at "+src+" s (muted).":"  No original layer.");
}
function showPlanFromServer(pl){
  PLAN={pieces:pl.pieces.map(function(p){return {source:p.source,start:p.start,seconds:p.seconds,index:p.index||0}}),total:pl.total,sample:false};
  drawLanes();
}
function previewPlan(forEdited){
  if(BUSY||!readyOrSay())return Promise.resolve();
  BUSY=true;["bPlan","bEdit","bSend"].forEach(function(i){$(i).disabled=true});actSay("Planning ...");
  var done=function(){BUSY=false;["bPlan","bEdit","bSend"].forEach(function(i){$(i).disabled=false})};
  return serverUp().then(function(up){
    if(!up){PLAN=samplePlan();drawLanes();FLOW.previewed=true;actSay("Sample layout shown (ClipPilot is not running behind this page).");return}
    var b=apiBody();b.output="plan";delete b.ref_layer;
    return api("POST","/api/auto",b).then(function(r){return waitJob(r.id,function(j){actSay("Planning ... "+(j.progress||j.state))})}).then(function(j){
      showPlanFromServer(j.plan);FLOW.previewed=true;actSay(PLAN.pieces.length+" piece(s), "+PLAN.total+" s.","good")});
  }).catch(function(e){
    actSay(e.status===401?"Log in first: open ClipPilot, sign in, then come back to this page.":e.message,"bad");
  }).then(function(){done();if(forEdited&&PLAN){FLOW.checked=true;$("prevBox").scrollIntoView({behavior:"smooth",block:"nearest"})}flowUpdate()});
}
function sendToTimeline(){
  if(BUSY||!readyOrSay())return;
  if(V.output!=="timeline"){actSay("Set Result to Final Cut Pro timeline first.","bad");SEL="output";refresh(true);return}
  BUSY=true;["bPlan","bEdit","bSend"].forEach(function(i){$(i).disabled=true});actSay("Sending ...");$("sentLine").textContent="";
  var done=function(){BUSY=false;["bPlan","bEdit","bSend"].forEach(function(i){$(i).disabled=false});flowUpdate()};
  serverUp().then(function(up){
    if(!up){actSay("Not sent: ClipPilot is not running behind this page. Use the command line or JSON on the right, or open this page from ClipPilot (Settings).","bad");return}
    var b=apiBody();b.output="timeline";b.ref_layer=!!V.ref_layer;
    return api("POST","/api/auto",b).then(function(r){
      FLOW.queued=true;FLOW.sent=true;FLOW.finished=false;flowUpdate();actSay("Sent. Making the timeline ...");
      return waitJob(r.id,function(j){actSay("Making the timeline ... "+(j.progress||j.state))})}).then(function(j){
      FLOW.finished=true;
      if(!j.timeline){actSay("Done.","good");return}
      var name=j.timeline;
      return fetch("/api/timelines/"+encodeURIComponent(name),{credentials:"same-origin"}).then(function(r){return r.text()}).then(function(xml){
        var doc=new DOMParser().parseFromString(xml,"application/xml"),spine=doc.querySelector("spine"),edited=0,orig=0,muted=0;
        if(spine){Array.prototype.forEach.call(spine.children,function(c){
          if(c.tagName!=="asset-clip")return;edited++;
          Array.prototype.forEach.call(c.children,function(k){if(k.tagName==="asset-clip"&&/^ORIG_/.test(k.getAttribute("name")||"")){orig++;var v=k.querySelector("adjust-volume");if(v&&v.getAttribute("amount")==="-96dB")muted++}})})}
        var both=edited>0&&orig===edited;
        var a=document.createElement("a");a.href="/api/timelines/"+encodeURIComponent(name);a.setAttribute("download",name);a.textContent="Download timeline";
        var s=$("sentLine");s.textContent="";
        s.appendChild(document.createTextNode("Timeline "+name+": "+edited+" edited piece(s), "+orig+" original-layer clip(s)"+(orig?", "+muted+" muted":"")+". "+(both?"Both layers are in the timeline. ":"ORIGINAL LAYER IS MISSING OR INCOMPLETE. ")));
        s.appendChild(a);
        actSay(both?"Timeline made, with both layers.":"Timeline made, but the original layer is not complete.",both?"good":"bad");
      });
    });
  }).catch(function(e){actSay(e.status===401?"Log in first: open ClipPilot, sign in, then come back to this page.":e.message,"bad");FLOW.sent=false;FLOW.queued=false}).then(done);
}
$("bPlan").onclick=function(){previewPlan(false)};
$("bEdit").onclick=function(){if(PLAN&&!BUSY){FLOW.checked=true;drawLanes();$("prevBox").scrollIntoView({behavior:"smooth",block:"nearest"});flowUpdate()}else previewPlan(true)};
$("bSend").onclick=sendToTimeline;
$("scrub").oninput=function(){scrubTo(+this.value)};
window.addEventListener("resize",function(){if(PLAN)scrubTo(+$("scrub").value)});

/* ============ start ============ */
applyModeRecs(true);refresh(true);