const $ = (id) => document.getElementById(id);
const show = (el, on) => { el.hidden = !on; };
const facts = { running: false, paused: false, chat: [], question: null, blocked: "", monitors: [], may_touch: false, touching: false };

// Pairing ------------------------------------------------------------------------------------------

function phoneName() {
  const agent = navigator.userAgent;
  const model = navigator.userAgentData?.model || agent.match(/Android[^;]*; ([^;)]+?)(?: Build|\))/)?.[1];
  if (model && model !== "K") return model;
  return /iPhone/.test(agent) ? "iPhone" : /iPad/.test(agent) ? "iPad" : /Android/.test(agent) ? "Android phone" : "Browser";
}

async function begin() {
  const code = new URLSearchParams(location.hash.slice(1)).get("pair");
  if (code) history.replaceState(null, "", "/"); // the code is not kept in the history
  let me = {};
  try { me = await (await fetch("/me")).json(); } catch { return setTimeout(begin, 2000); }
  if (me.paired) return open();
  show($("pair"), true);
  if (!code) {
    $("pair-text").textContent = "This phone isn't connected yet. On your PC, open SkyHover's Settings > Phone, choose Add a phone, and scan the code with your camera.";
    return;
  }
  $("pair-text").textContent = "See your PC and use SkyHover from this phone.";
  show($("pair-go"), true);
  $("pair-go").onclick = async () => {
    show($("pair-go"), false);
    const number = String(1000 + (crypto.getRandomValues(new Uint16Array(1))[0] % 9000));
    $("pair-number").textContent = number;
    show($("pair-number"), true);
    $("pair-text").textContent = "Now say yes on your PC. Check that it shows this number.";
    let name = phoneName();
    try { name = (await navigator.userAgentData?.getHighEntropyValues(["model"]))?.model || name; } catch { /* keep it */ }
    try {
      const reply = await fetch("/pair", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ code, name, number }) });
      const data = await reply.json();
      if (data.paired) { show($("pair"), false); return open(); }
      $("pair-text").textContent = data.error || "That didn't work.";
    } catch { $("pair-text").textContent = "The PC can't be reached. Try again."; }
    show($("pair-number"), false);
  };
}

// Connection ---------------------------------------------------------------------------------------

let ws = null, retry = 500, offlineTimer = 0;
const say = (t, more = {}) => { if (ws?.readyState === 1) ws.send(JSON.stringify({ t, ...more })); };

function open() {
  show($("app"), true);
  ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/live");
  ws.binaryType = "arraybuffer";
  ws.onopen = () => { retry = 500; clearTimeout(offlineTimer); offlineTimer = 0; show($("offline"), false); look(); if (mic?.open) say("sound", { do: "open" }); };
  ws.onmessage = ({ data }) => (typeof data === "string" ? hear(JSON.parse(data)) : draw(data));
  ws.onclose = ({ code }) => {
    ws = null;
    facts.touching = false;
    render();
    known = null; if (code === 4401) { show($("app"), false); return begin(); }
    offlineTimer ||= setTimeout(() => {
      $("offline").textContent = code === 4429 ? "Too many phones are connected" : "Reconnecting to your PC…";
      show($("offline"), true);
    }, 700);
    setTimeout(open, retry);
    retry = Math.min(retry * 1.7, 8000);
  };
}

function hear(m) {
  if (m.t === "facts") { delete m.t; Object.assign(facts, m); render(); }
  else if (m.t === "screen") newScreen(m);
  else if (m.t === "pointer") { pointer = m; placePointer(); }
  else if (m.t === "heard") heard(m.text);
  else if (m.t === "hearing") { if (mic?.open) tell(m.text, false, 8000); }
  else if (m.t === "ears") earsAre(m.on, m.why);
  else if (m.t === "hush") ear?.node.port.postMessage("hush"); // somebody cut in
}

document.addEventListener("visibilitychange", () => (document.hidden ? (stopMic(false), own?.abort(), say("view", { on: false })) : look()));

// The picture ----------------------------------------------------------------------------------------

const canvas = $("screen"), pen = canvas.getContext("2d", { alpha: false });
const NAMES = { saver: "Less data", normal: "Normal picture", sharp: "Sharp picture" };
let quality = localStorage.quality in NAMES ? localStorage.quality : navigator.connection?.saveData ? "saver" : "normal";
let monitor = null, pointer = null, chain = Promise.resolve();
const look = () => { if (!document.hidden) { say("view", { on: true, monitor, quality }); wantSound(); } };

function newScreen({ w, h, monitor: id }) {
  chain = chain.then(() => {
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    monitor = id;
    renderOptions();
    settle();
  });
}

function draw(buffer) {
  const v = new DataView(buffer);
  if (v.getUint8(0) === 3) return play(buffer, v);
  if (v.getUint8(0) !== 1) return;
  const n = v.getUint32(1), x = v.getUint16(5), y = v.getUint16(7), last = v.getUint8(13);
  const picture = createImageBitmap(new Blob([new Uint8Array(buffer, 14)], { type: "image/jpeg" }));
  chain = chain.then(async () => {
    try { const p = await picture; pen.drawImage(p, x, y); p.close(); } catch { /* the next one replaces it */ }
    if (last) say("drawn", { n });
  });
}

// Zoom and place: `view` moves the sheet inside the stage
const stage = $("stage"), sheet = $("sheet"), view = { z: 1, x: 0, y: 0 };
const probe = document.createElement("div");
probe.style.cssText = "position:fixed;visibility:hidden;width:0;height:var(--low)";
document.body.append(probe);

function box() { // where the picture is on the unzoomed sheet
  const W = stage.clientWidth, low = probe.offsetHeight, H = Math.max(80, stage.clientHeight - low);
  const s = Math.min(W / canvas.width, H / canvas.height), w = canvas.width * s, h = canvas.height * s;
  const free = H - h; // a low, wide picture on a tall phone sits above the middle, clear of the pill
  return { W, H: stage.clientHeight - low, w, h, left: (W - w) / 2, top: low ? free / 2 : Math.max(0, Math.min(free / 2, (free - 90) / 2)) };
}

function settle() {
  const b = box();
  Object.assign(canvas.style, { left: b.left + "px", top: b.top + "px", width: b.w + "px", height: b.h + "px" });
  view.z = Math.min(8, Math.max(1, view.z));
  // While zoomed in, every edge can be brought clear of the pill
  const keep = (at, room, start, size, spare) => {
    if (view.z <= 1.02) return 0;
    const low = room - spare - (start + size) * view.z, high = -start * view.z;
    return low > high ? (low + high) / 2 : Math.min(high, Math.max(low, at));
  };
  view.x = keep(view.x, b.W, b.left, b.w, 0);
  view.y = keep(view.y, b.H, b.top, b.h, 70);
  sheet.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.z})`;
  sheet.style.setProperty("--zoom", view.z);
  show($("fit"), view.z > 1.02);
  placePointer();
}

function zoomAt(px, py, by) {
  const z = Math.min(8, Math.max(1, view.z * by)), k = z / view.z;
  view.x = px - (px - view.x) * k;
  view.y = py - (py - view.y) * k;
  view.z = z;
  settle();
}

function onPC(p) { // from a place on the stage to a place on the PC's screen, 0 to 1
  const b = box();
  return { x: ((p.x - view.x) / view.z - b.left) / b.w, y: ((p.y - view.y) / view.z - b.top) / b.h };
}

function placePointer() {
  const inside = pointer && pointer.x >= 0 && pointer.x <= 1 && pointer.y >= 0 && pointer.y <= 1;
  show($("pointer"), Boolean(inside));
  if (!inside) return;
  const b = box();
  $("pointer").style.transform = `translate(${b.left + pointer.x * b.w}px, ${b.top + pointer.y * b.h}px)`;
}

function follow() { // keep the pointer in view while zoomed in
  if (!pointer || view.z <= 1.02) return;
  const b = box(), x = view.x + (b.left + pointer.x * b.w) * view.z, y = view.y + (b.top + pointer.y * b.h) * view.z;
  const m = Math.min(70, b.W / 5, b.H / 5);
  if (x < m) view.x += m - x; else if (x > b.W - m) view.x -= x - (b.W - m);
  if (y < m) view.y += m - y; else if (y > b.H - m - 60) view.y -= y - (b.H - m - 60);
  settle();
}
new ResizeObserver(settle).observe(stage);

// Fingers --------------------------------------------------------------------------------------------

// Two ways to use the PC. "touch": a tap clicks right there, a slide scrolls, holding is a right
// click, and holding then moving drags. "pad": a slide moves the pointer from wherever it is, a tap
// clicks at the pointer, two fingers scroll. Pinching always zooms.
let way = localStorage.way === "pad" ? "pad" : "touch";
const SLOP = 12; // a finger that means to stay put still wobbles this much
let sent = 0, waiting = { dx: 0, dy: 0, wx: 0, wy: 0 };

function flush() {
  sent = 0;
  const { dx, dy, wx, wy } = waiting;
  waiting = { dx: 0, dy: 0, wx: 0, wy: 0 };
  if (dx || dy) {
    say("move", { dx, dy });
    if (pointer && canvas.width > 16) { // show it at once; the PC's own position follows
      const m = facts.monitors.find((o) => o.id === monitor) || { w: canvas.width, h: canvas.height };
      pointer = { x: Math.min(1, Math.max(0, pointer.x + dx / m.w)), y: Math.min(1, Math.max(0, pointer.y + dy / m.h)) };
      placePointer();
      follow();
    }
  }
  if (wx || wy) say("wheel", { dx: wx, dy: wy });
}
const soon = () => { sent ||= requestAnimationFrame(flush); };
const flushNow = () => { if (sent) { cancelAnimationFrame(sent); flush(); } };

function pointAt(p) { // put the PC's pointer under the finger; false if that is beside the picture
  const at = onPC(p);
  if (at.x < 0 || at.x > 1 || at.y < 0 || at.y > 1) return false;
  say("to", at);
  pointer = at;
  placePointer();
  return true;
}

function ringAt(p) {
  const ring = $("ring");
  show(ring, false);
  ring.style.translate = `${p.x}px ${p.y}px`;
  void ring.offsetWidth; // start the animation again
  show(ring, true);
}

const down = new Map();
let first = null, began = 0, most = 0, far = false, held = false, drag = false, hold = 0, gap = 0, mode = "", tapped = 0;
const middle = () => { const p = [...down.values()]; return { x: p.reduce((s, q) => s + q.x, 0) / p.length, y: p.reduce((s, q) => s + q.y, 0) / p.length }; };
const spread = () => { const [a, b] = [...down.values()]; return Math.hypot(a.x - b.x, a.y - b.y); };
const local = (e) => { const r = stage.getBoundingClientRect(); return { x: e.clientX - r.left, y: e.clientY - r.top }; };

stage.addEventListener("pointerdown", (e) => {
  e.preventDefault();
  try { stage.setPointerCapture(e.pointerId); } catch { /* already gone */ }
  down.set(e.pointerId, local(e));
  clearTimeout(hold);
  awake();
  if (down.size === 1) {
    first = local(e); began = performance.now(); most = 1; far = held = drag = false; mode = "";
    if (facts.touching) hold = setTimeout(() => {
      if (down.size !== 1 || far) return;
      held = true;
      navigator.vibrate?.(20);
      if (way === "pad") { drag = true; say("button", { b: "left", down: true }); } else pointAt(first);
    }, 430);
  } else {
    most = Math.max(most, down.size);
    gap = down.size === 2 ? spread() : 0;
    first = middle();
    if (drag) { drag = false; say("button", { b: "left", down: false }); }
  }
});

stage.addEventListener("pointermove", (e) => {
  if (!down.has(e.pointerId)) return;
  const was = middle();
  down.set(e.pointerId, local(e));
  const now = middle();
  let dx = now.x - was.x, dy = now.y - was.y;
  if (!far) {
    const wide = down.size === 2 ? Math.abs(spread() - gap) : 0;
    if (Math.hypot(now.x - first.x, now.y - first.y) < SLOP && wide < SLOP) return;
    far = true;
    dx = now.x - first.x; dy = now.y - first.y; // nothing of the slide is lost
    if (down.size === 1 && facts.touching && way === "touch") {
      if (held) { drag = pointAt(first); if (drag) say("button", { b: "left", down: true }); } else pointAt(first);
    }
  }
  if (down.size === 1 && most === 1) {
    if (!facts.touching) { view.x += dx; view.y += dy; settle(); }
    else if (way === "pad") {
      const speed = Math.hypot(dx, dy), gain = (1.2 + Math.min(2.4, speed / 7)) / Math.sqrt(view.z);
      waiting.dx += dx * gain; waiting.dy += dy * gain;
      soon();
    } else if (drag) pointAt(now);
    else { waiting.wx -= dx * 3; waiting.wy -= dy * 3; soon(); }
  } else if (down.size === 2) {
    const wide = spread();
    if (!mode) mode = Math.abs(wide - gap) > SLOP || !facts.touching || (way === "touch" && view.z > 1.02) ? "zoom" : "scroll";
    if (mode === "zoom") { view.x += dx; view.y += dy; zoomAt(now.x, now.y, wide / (gap || wide)); gap = wide; }
    else { waiting.wx -= dx * 3; waiting.wy -= dy * 3; soon(); }
  }
});

function lift(e) {
  const at = down.get(e.pointerId);
  if (!down.delete(e.pointerId) || down.size) return;
  clearTimeout(hold);
  flushNow();
  if (drag) { drag = false; say("button", { b: "left", down: false }); return; }
  if (e.type === "pointercancel" || far) return;
  const now = performance.now();
  if (facts.touching) {
    const right = most > 1 || (held && way === "touch");
    if (way === "touch" && !pointAt(most > 1 ? first : at)) return;
    say("click", { b: right ? "right" : "left" });
    const tip = $("pointer").getBoundingClientRect(), room = stage.getBoundingClientRect();
    ringAt(way === "touch" ? at : { x: tip.left - room.left, y: tip.top - room.top });
    if (!right) navigator.vibrate?.(8);
  } else if (now - tapped < 320) {
    if (view.z > 1.02) { view.z = 1; settle(); } else zoomAt(at.x, at.y, 2.5);
    tapped = 0;
    return;
  } else if (now - began < 400 && !$("log").hidden) toggleLog(false);
  tapped = now;
}
stage.addEventListener("pointerup", lift);
stage.addEventListener("pointercancel", lift);

// Keys -----------------------------------------------------------------------------------------------

const mods = new Set();
$("keys").addEventListener("pointerdown", (e) => { if (document.activeElement === box2) e.preventDefault(); }); // the keyboard stays
$("keys").addEventListener("click", ({ target: b }) => {
  if (b.dataset.mod) {
    mods.has(b.dataset.mod) ? mods.delete(b.dataset.mod) : mods.add(b.dataset.mod);
    b.classList.toggle("on", mods.has(b.dataset.mod));
  } else if (b.dataset.key) {
    if (b.dataset.sure && b.textContent !== "Sure?") {
      const text = b.textContent;
      b.textContent = "Sure?";
      setTimeout(() => { b.textContent = text; }, 2500);
      return;
    }
    key(b.dataset.key, b.dataset.with);
  }
});

function key(k, more) {
  say("key", { k, mods: [...mods, ...(more ? [more] : [])] });
  mods.clear();
  for (const b of $("keys").querySelectorAll(".on")) b.classList.remove("on");
}

// The phone's keyboard types on the PC. One character always stays in the box, so that Backspace is noticed.
const box2 = $("catch"), KEEP = "\u200b";
let written = KEEP;
const resetBox = () => { box2.value = written = KEEP; box2.setSelectionRange(1, 1); };
box2.addEventListener("focus", () => { resetBox(); $("type").classList.add("on"); show($("keys"), true); });
box2.addEventListener("blur", () => { $("type").classList.remove("on"); setTimeout(() => { if (document.activeElement !== box2) show($("keys"), false); }, 250); });
box2.addEventListener("input", () => {
  const now = box2.value;
  let same = 0;
  while (same < written.length && same < now.length && written[same] === now[same]) same++;
  const gone = [...written.slice(same)].length, add = now.slice(same);
  if (mods.size && add.length === 1) key(add);
  else {
    for (let i = 0; i < gone; i++) say("key", { k: "backspace" });
    if (add) say("text", { s: add });
  }
  written = now;
  if (!now || now.length > 120 || add.endsWith("\n")) resetBox();
});
box2.addEventListener("keydown", (e) => {
  const named = { ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down", Escape: "esc", Tab: "tab" }[e.key];
  if (named) { e.preventDefault(); key(named); }
});
$("type").addEventListener("pointerdown", (e) => e.preventDefault()); // keep the keyboard as it is
$("type").onclick = () => (document.activeElement === box2 ? box2.blur() : box2.focus());

// Asking ----------------------------------------------------------------------------------------------

const words = $("words");
$("write").onclick = () => toggleAsk($("ask").hidden);
function toggleAsk(on) {
  show($("ask"), on);
  $("write").classList.toggle("on", on);
  if (on) { toggleLog(false); words.focus(); } else words.blur();
}
$("ask").onsubmit = (e) => {
  e.preventDefault();
  const text = words.value.trim();
  if (text) say(facts.paused ? "resume" : "ask", { text });
  words.value = "";
  toggleAsk(false);
};
$("stop").onclick = () => say("stop");
$("resume").onclick = () => say("resume");
$("yes").onclick = () => answer(true);
$("no").onclick = () => answer(false);
function answer(yes, pick = -1) { if (facts.question) { say("answer", { id: facts.question.id, yes, pick }); show($("question"), false); } }
$("control").onclick = () => {
  if (!facts.may_touch) return tell("Touch is off. On your PC, open Settings > Phone and switch on \u201cLet phones use the mouse and keyboard\u201d.");
  if (!facts.touching) tell(way === "touch" ? "Tap to click. Slide to scroll. Hold for a right click." : "Slide to move the pointer. Tap to click. Two fingers scroll.");
  say("control", { on: !facts.touching });
};
$("quality").onclick = () => {
  const all = Object.keys(NAMES);
  quality = localStorage.quality = all[(all.indexOf(quality) + 1) % all.length];
  renderOptions();
  look();
};
$("way").onclick = () => { way = localStorage.way = way === "touch" ? "pad" : "touch"; renderOptions(); };
$("monitor").onclick = () => {
  const ids = facts.monitors.map((m) => m.id);
  monitor = ids[(ids.indexOf(monitor) + 1) % ids.length];
  view.z = 1;
  look();
};
$("fit").onclick = () => { view.z = 1; settle(); };

// The pill: small on request, and faint while the picture is being used
let rest = 0;
function awake() { $("pill").classList.remove("quiet"); clearTimeout(rest); rest = setTimeout(() => $("pill").classList.add("quiet"), 3500); }
$("dock").addEventListener("pointerdown", awake);
$("small").onclick = () => {
  const small = $("pill").classList.toggle("small");
  localStorage.small = small ? "1" : "";
  $("small").setAttribute("aria-label", small ? "Show the buttons" : "Hide the buttons");
  if (small) { toggleLog(false); toggleAsk(false); }
};
if (localStorage.small) $("small").click();
$("open-log").onclick = () => toggleLog($("log").hidden);
$("hide").onclick = () => toggleLog(false);
function toggleLog(on) {
  show($("log"), on);
  $("open-log").setAttribute("aria-expanded", String(on));
  if (!on) return;
  toggleAsk(false);
  show($("toast"), false);
  show($("dot"), false);
  $("chat").scrollTop = $("chat").scrollHeight;
}
awake();

// Sound from the PC: what it plays, and SkyHover's answers. A browser only allows it after a tap.
// It goes on while the phone's screen is off, so answers are heard with the phone in a pocket.
let ear = null;
const LOUD = new Float32Array(256).map((_, i) => { const y = i / 127.5 - 1; return (Math.sign(y) * (Math.pow(256, Math.abs(y)) - 1)) / 255; });
function play(buffer, v) {
  const small = v.getUint8(1) === 2, channels = v.getUint8(2), rate = v.getUint16(3) * 10, what = v.getUint8(5);
  if (!ear || own || (mic && !(mic.open && what === 1))) return; // an open microphone would hear the PC's sound; SkyHover's voice may play
  const samples = small ? Float32Array.from(new Uint8Array(buffer, 6), (b) => LOUD[b]) : Float32Array.from(new Int16Array(buffer, 6), (s) => s / 32768);
  ear.node.port.postMessage({ what, rate, channels, samples }, [samples.buffer]);
}
async function listen(on) {
  if (on && !ear) {
    try {
      const ctx = new AudioContext({ latencyHint: "interactive" });
      await ctx.audioWorklet.addModule("/player.js");
      const node = new AudioWorkletNode(ctx, "player", { numberOfInputs: 0, outputChannelCount: [2] });
      node.connect(ctx.destination);
      await ctx.resume();
      ear = { ctx, node };
    } catch { return tell("This browser can't play the PC's sound."); }
  } else if (!on && ear) { ear.ctx.close(); ear = null; }
  localStorage.sound = on ? "1" : "";
  $("hear").setAttribute("aria-pressed", String(on));
  wantSound();
}
const wantSound = () => say("listen", { on: Boolean(ear), how: quality });
$("hear").onclick = () => { const on = !ear; listen(on); if (on) tell("You'll hear your PC and SkyHover's answers here. You can mute the PC itself."); };
// It was on last time: the first tap anywhere brings it back
if (localStorage.sound) addEventListener("pointerup", (e) => { if (!ear && !e.target.closest?.("#hear")) listen(true); }, { once: true, capture: true });

// Speaking. Open: tap once and go on talking; the PC notices where each request ends. Single: tap, talk, tap again.
let mic = null;
$("mic").onclick = () => {
  if (own) own.stop();
  else if (mic) stopMic(true);
  else if (ears === "phone") ownMic();
  else startMic();
};

// Or the phone's own speech service: Google's on Android, Apple's on iPhone. It may send the sound to
// them, and it listens for one language, so the PC's recognition stays the one to start with.
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
const TONGUES = [...new Set([...(navigator.languages || []), navigator.language, "en-US"].filter((l) => l?.includes("-")))];
const tongueName = (code) => { try { return new Intl.DisplayNames([code], { type: "language" }).of(code); } catch { return code; } };
const EARS = { // how the microphone works, one after the other
  open: ["Mic: stays open", "Tap once, then talk, one request after another. Your PC notices when you've finished. Your voice goes nowhere else."],
  one: ["Mic: tap to send", "Tap, talk, and tap again to send. Your PC listens, and your voice goes nowhere else."],
  ...(Recognition && { phone: ["Mic: phone's service", "The phone's own speech service listens now, one request at a time. It may send your voice to Google or Apple."] }),
};
let own = null, ears = localStorage.ears in EARS ? localStorage.ears : "open";
let tongue = TONGUES.includes(localStorage.tongue) ? localStorage.tongue : TONGUES[0];
async function ownMic() {
  const r = new Recognition();
  own = r;
  Object.assign(r, { lang: tongue, interimResults: true, continuous: false, maxAlternatives: 4 });
  try { // on the phone itself, where the browser can
    if ((await Recognition.available?.({ langs: [tongue], processLocally: true })) === "available") r.processLocally = true;
  } catch { /* older browsers */ }
  let best = "", also = [];
  r.onresult = ({ results }) => {
    const all = [...results];
    best = all.map((o) => o[0].transcript).join(" ").trim();
    also = all.length === 1 ? [...all[0]].slice(1).map((o) => o.transcript.trim()).filter((o) => o && o !== best) : [];
    tell(best || "Listening\u2026", false, 60000);
  };
  const done = () => { if (own === r) own = null; $("mic").classList.remove("on"); };
  r.onerror = ({ error }) => {
    done();
    if (error === "aborted" || error === "no-speech") return show($("toast"), false);
    tell({ "not-allowed": "The microphone isn't allowed for this page. You can change that in your browser's site settings.",
      "service-not-allowed": "This browser doesn't let web pages use the phone's speech service. Use the PC's instead.",
      "language-not-supported": "The phone's speech service doesn't have this language.",
      network: "The phone's speech service needs the internet." }[error] || "The phone's speech service stopped. Try again, or use the PC's.", true);
  };
  r.onend = () => {
    const was = own === r;
    done();
    if (!was) return;
    if (best) say(facts.paused ? "resume" : "ask", { text: best, spoken: true, also });
    else show($("toast"), false);
  };
  ear?.node.port.postMessage("hush");
  $("mic").classList.add("on");
  tell("Listening\u2026", false, 60000);
  try { r.start(); } catch { done(); }
}
$("ears").onclick = () => {
  const all = Object.keys(EARS);
  ears = localStorage.ears = all[(all.indexOf(ears) + 1) % all.length];
  if (mic) stopMic(false);
  tell(EARS[ears][1]);
  renderOptions();
};
$("tongue").onclick = () => { tongue = localStorage.tongue = TONGUES[(TONGUES.indexOf(tongue) + 1) % TONGUES.length]; renderOptions(); };
async function startMic() {
  try {
    const sound = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    const ctx = new AudioContext();
    await ctx.audioWorklet.addModule("/recorder.js");
    const node = new AudioWorkletNode(ctx, "recorder"), open = ears === "open";
    node.port.onmessage = ({ data }) => { if (mic && ws?.readyState === 1) ws.send(data); };
    ear?.node.port.postMessage("hush");
    say("sound", { do: open ? "open" : "start" });
    ctx.createMediaStreamSource(sound).connect(node);
    mic = { sound, ctx, open, limit: open ? 0 : setTimeout(() => stopMic(true), 58000) };
    $("mic").classList.add("on");
    if (open) {
      sound.getAudioTracks()[0].onended = () => { if (mic?.open) { stopMic(true); tell("Your phone closed the microphone.", true); } };
      try { mic.awake = await navigator.wakeLock?.request("screen"); } catch { /* not allowed now */ }
      $("mic").setAttribute("aria-label", "Stop listening");
      tell("Listening. Just talk, one request after another. Tap the microphone to stop.", false, 7000);
    } else {
      $("mic").setAttribute("aria-label", "Send what I said");
      tell("Listening. Tap the microphone again to send.", false, 60000);
    }
  } catch { tell("The microphone isn't allowed for this page. You can change that in your browser's site settings."); }
}
function stopMic(use) {
  if (!mic) return;
  const { sound, ctx, limit, open, awake: screen } = mic;
  clearTimeout(limit);
  screen?.release?.();
  sound.getTracks().forEach((t) => { t.onended = null; t.stop(); });
  setTimeout(() => {
    mic = null;
    ctx.close();
    say("sound", { do: open ? "close" : use ? "end" : "cancel" });
  }, use ? 150 : 0);
  $("mic").classList.remove("on");
  $("mic").setAttribute("aria-label", "Speak");
  if (use && !open) tell("One moment…", false, 20000); else show($("toast"), false);
}
function heard(text) {
  if (!text) tell("I didn't catch that. Try again, closer to the phone.");
  else if (mic?.open) tell("\u201c" + text + "\u201d", false, 3500);
}
function earsAre(on, why) { // the PC closed the open microphone
  if (on || !mic?.open) return;
  stopMic(true);
  tell(why === "quiet" ? "Nothing was said for a minute, so the microphone is off." : "The microphone is off.", false, 4000);
}

// Showing what is going on --------------------------------------------------------------------------------

// The newest answer shows for a moment above the pill, and stays in the log.
let toastTimer = 0, known = null;
function tell(text, bad = false, lasts = Math.min(14000, 2500 + text.length * 55)) {
  $("toast").textContent = text;
  $("toast").classList.toggle("bad", bad);
  show($("toast"), true);
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => show($("toast"), false), lasts);
}
$("toast").onclick = () => { show($("toast"), false); toggleLog(true); };

function renderChat() {
  const key = JSON.stringify(facts.chat);
  if (key === known) return;
  const first = known === null, last = facts.chat.at(-1);
  known = key;
  $("chat").replaceChildren(...facts.chat.map(({ who, text }) => {
    const p = document.createElement("p");
    p.className = who;
    p.textContent = text;
    return p;
  }));
  $("chat").scrollTop = $("chat").scrollHeight;
  if (first || !last || !$("log").hidden) return;
  if (last.who.startsWith("you")) tell("\u201c" + last.text + "\u201d", false, 2500);
  else { tell(last.text, last.who.includes("bad")); show($("dot"), true); }
}

function renderOptions() {
  $("quality").textContent = NAMES[quality];
  $("way").textContent = way === "touch" ? "Tap to click" : "Trackpad";
  show($("ears"), Boolean(Recognition));
  $("ears").textContent = EARS[ears][0];
  show($("tongue"), Boolean(Recognition) && ears === "phone" && TONGUES.length > 1);
  $("tongue").textContent = tongueName(tongue);
  const at = facts.monitors.findIndex((m) => m.id === monitor);
  show($("monitor"), facts.monitors.length > 1);
  $("monitor").textContent = `Screen ${at + 1} of ${facts.monitors.length}`;
}

// What waits its turn, power mode and starting again
let listed = "", sure = 0;
function renderRoutine() {
  $("power").textContent = facts.power ? "Power: on" : "Power: off";
  $("power").setAttribute("aria-pressed", String(Boolean(facts.power)));
  if (!sure) $("restart").textContent = "Restart";
  const jobs = facts.waiting || [], key = JSON.stringify([jobs, facts.held]);
  show($("waiting"), jobs.length > 0);
  if (key === listed) return;
  listed = key;
  const rows = jobs.map(({ id, text }, n) => {
    const row = document.createElement("div"), name = document.createElement("span"), gone = document.createElement("button");
    name.textContent = `${n + 1}. ${text}`;
    gone.textContent = "✕";
    gone.setAttribute("aria-label", `Remove: ${text}`);
    gone.onclick = () => say("unlist", { id });
    row.append(name, gone);
    return row;
  });
  const title = document.createElement("strong");
  title.textContent = `${jobs.length} waiting`;
  const go = document.createElement("button");
  go.textContent = "Go on";
  go.className = "go";
  go.onclick = () => say("go");
  $("waiting").replaceChildren(title, ...rows, ...(facts.held ? [go] : []));
}
$("power").onclick = () => say("power", { on: !facts.power });
$("restart").onclick = () => { // twice, as it ends the job in hand
  clearTimeout(sure);
  if ($("restart").textContent === "Sure?") { sure = 0; say("restart"); tell("Restarting SkyHover\u2026"); renderRoutine(); return; }
  $("restart").textContent = "Sure?";
  sure = setTimeout(() => { sure = 0; renderRoutine(); }, 4000);
};

let asked = 0, warned = "";
function render() {
  const f = facts, q = f.question;
  show($("job"), Boolean(f.running) && !q);
  $("job").classList.toggle("warn", Boolean(f.stalled));
  $("job-text").textContent = f.paused && f.touching ? "You have control. The job waits." : f.step || f.title || "";
  $("job-time").textContent = f.time || "";
  $("bar").firstElementChild.style.width = `${Math.round((f.share || 0) * 100)}%`;
  show($("resume"), Boolean(f.paused));
  show($("stop"), Boolean(f.running));
  show($("question"), Boolean(q));
  if (q) {
    $("question-title").textContent = q.title;
    $("question-text").textContent = q.text;
    $("question-reason").textContent = q.reason;
    $("yes").textContent = q.yes;
    $("no").textContent = q.no;
    const options = q.options || [];
    show($("yes"), !options.length && Boolean(q.yes));  // else it is answered in words
    show($("choices"), options.length > 0);
    if (q.id !== asked) $("choices").replaceChildren(...options.map((name, n) => {
      const b = document.createElement("button");
      b.textContent = `${n + 1}   ${name}`;
      b.onclick = () => answer(true, n);
      return b;
    }));
    if (q.id !== asked) { asked = q.id; toggleLog(false); toggleAsk(false); show($("toast"), false); navigator.vibrate?.([60, 60, 60]); }
  }
  $("control").setAttribute("aria-pressed", String(f.touching));
  show($("type"), f.touching);
  if (!f.touching && document.activeElement === box2) box2.blur();
  if (!mic) words.placeholder = f.paused ? "What should I do differently?" : "What should I do?";
  const why = {
    locked: "Your PC is locked, or Windows is asking for permission. That can only be answered at the PC.",
    admin: "This program runs as administrator, so Windows doesn't let SkyHover click in it.",
  }[f.blocked];
  if (f.blocked !== warned) { if (why && (f.blocked === "locked" || f.touching)) tell(why, true, 9000); warned = f.blocked; }
  renderChat();
  renderOptions();
  renderRoutine();
}

renderOptions();
addEventListener("hashchange", () => location.reload()); // a code was scanned while this page was open
begin();
