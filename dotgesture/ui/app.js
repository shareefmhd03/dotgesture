"use strict";
/* DotGesture window: talks to the local server in web.py. Every call carries the token from the URL. */

const TOKEN = new URLSearchParams(location.search).get("t") || "";
const $ = (id) => document.getElementById(id);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, body) {
  const opt = { headers: { "X-Token": TOKEN }, cache: "no-store" };
  if (body !== undefined) { opt.method = "POST"; opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, opt);
  const data = await r.json().catch(() => ({}));
  if (!r.ok && data.ok === undefined) data.ok = false;
  return data;
}

let toastTimer;
function toast(msg, bad = false) {
  const t = $("toast");
  t.textContent = msg; t.className = "toast on" + (bad ? " bad" : "");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => (t.className = "toast"), 2600);
}

/* ------------------------------------------------------------------ words */
const GLYPH = {
  point: "☝️", L: "👉", pinch: "🤏", pinch_middle: "🤌", ok: "👌", peace: "✌️", three: "3", four: "4",
  open_palm: "🖐️", fist: "✊", thumbs_up: "👍", thumbs_down: "👎", rock: "🤘", call: "🤙", love: "🤟", pinky: "𝗜",
  swipe_left: "⬅", swipe_right: "➡", swipe_up: "⬆", swipe_down: "⬇",
};
const ACTIONS = [
  ["hotkey", "Press keys", "A shortcut or media key"],
  ["mouse", "Mouse click", "Click, double-click or drag"],
  ["scroll", "Scroll", "Move your hand up or down"],
  ["app_switch", "Switch apps", "Hold still: all apps show; slide, fist picks"],
  ["launch", "Open something", "An app, website, file or folder"],
  ["type", "Type text", "Types words for you"],
  ["key_hold", "Hold a key", "Keeps a key down while held"],
  ["pause", "Pause / resume", "Stops everything until repeated"],
  ["none", "Nothing", "Switches this gesture off"],
];
const ACTION_LABEL = Object.fromEntries(ACTIONS.map(([k, l]) => [k, l]));
const CONTINUOUS = ["mouse", "scroll", "key_hold", "app_switch"];
const MOUSE = [["left:click_drag", "Left click (hold to drag)"], ["left:click", "Left click"], ["left:double", "Double-click"],
  ["right:click", "Right click"], ["middle:click", "Middle click"], ["left:drag", "Drag (button held)"]];
const KEY_NAMES = { volumeup: "Volume up", volumedown: "Volume down", volumemute: "Mute", playpause: "Play / pause",
  nexttrack: "Next track", prevtrack: "Previous track", win: "Win", ctrl: "Ctrl", alt: "Alt", shift: "Shift",
  esc: "Esc", tab: "Tab", del: "Del", pageup: "Page up", pagedown: "Page down", enter: "Enter", space: "Space" };
const KEY_CHIPS = ["playpause", "volumeup", "volumedown", "volumemute", "nexttrack", "ctrl+tab", "ctrl+shift+tab",
  "alt+tab", "alt+left", "win+d", "win+shift+s", "f11", "space", "esc"];
const APP_NAMES = { "chrome.exe": "Chrome", "msedge.exe": "Edge", "brave.exe": "Brave", "firefox.exe": "Firefox",
  "powerpnt.exe": "PowerPoint", "winword.exe": "Word", "excel.exe": "Excel", "vlc.exe": "VLC", "spotify.exe": "Spotify",
  "code.exe": "VS Code", "explorer.exe": "File Explorer", "applicationframehost.exe": "Store apps" };
const SUGGESTED_APPS = ["chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "vlc.exe", "spotify.exe",
  "powerpnt.exe", "winword.exe", "excel.exe", "code.exe", "explorer.exe"];

let META = null, S = null;
const seenApps = new Set();

const gname = (g) => (META?.names[g]) || (g in (S?.custom || {}) ? "★ " + g.replace(/_/g, " ") : g);
const appName = (exe) => APP_NAMES[exe] || exe.replace(/\.exe$/i, "").replace(/^./, (c) => c.toUpperCase());
const profLabel = (p) => (p === "default" ? "All apps" : appName(p));
const prettyKeys = (v) => v.split("+").map((k) => k.trim()).filter(Boolean)
  .map((k) => KEY_NAMES[k.toLowerCase()] || (k.length <= 3 ? k.toUpperCase() : k[0].toUpperCase() + k.slice(1))).join(" + ");

function describe(m) {
  const a = m.action, v = m.value || "";
  if (a === "hotkey") return v ? "Press " + prettyKeys(v) : "Press keys (not set)";
  if (a === "key_hold") return "Hold " + prettyKeys(v);
  if (a === "mouse") return (MOUSE.find(([k]) => k === (v || "left:click")) || [, v])[1];
  if (a === "scroll") return "Scroll — move hand up / down";
  if (a === "app_switch") return "Switch apps — hold still, slide, fist picks";
  if (a === "type") return `Type “${v}”`;
  if (a === "launch") return "Open " + (m.label || v.replace(/[\\/]+$/, "").split(/[\\/]/).pop() || v);
  return ACTION_LABEL[a] || a;
}
function describeWhen(m) {
  if (CONTINUOUS.includes(m.action)) return "while held";
  if (m.action === "none") return "off";
  if (m.trigger === "hold") return `hold ${((m.hold_ms ?? S.settings.hold_ms) / 1000).toFixed(1)} s`;
  if (m.trigger === "repeat") return "repeats";
  return "once";
}

/* ------------------------------------------------------------------ navigation */
let view = "live";
function go(v) {
  view = v;
  $$(".nav").forEach((b) => b.classList.toggle("on", b.dataset.view === v));
  $$(".view").forEach((s) => s.classList.toggle("on", s.id === "view-" + v));
  if (v === "activity") lastLogCount = -1;
  syncStream();
}
$$(".nav").forEach((b) => b.addEventListener("click", () => go(b.dataset.view)));
$$("[data-goto]").forEach((b) => b.addEventListener("click", () => go(b.dataset.goto)));

/* ------------------------------------------------------------------ camera stream */
let streamOn = null;
function syncStream() {
  if (!S) return;
  const picture = S.running && !document.hidden;
  const live = picture && view === "live" && S.settings.show_preview;
  const teach = picture && view === "teach" && (S.settings.show_preview || S.recording);
  const want = live ? "live" : teach ? "teach" : null;
  $("teachStage").classList.toggle("on", !!teach);
  if (want === streamOn) return;
  for (const id of ["stream", "teachStream"]) $(id).src = "data:,"; // closes the open stream
  if (want) $(want === "live" ? "stream" : "teachStream").src = `/stream?t=${encodeURIComponent(TOKEN)}&n=${Date.now()}`;
  streamOn = want;
}
document.addEventListener("visibilitychange", syncStream);

/* ------------------------------------------------------------------ state polling */
let lastVersion = -1, lastLogCount = -1, failures = 0;
async function poll() {
  try {
    const wantLogs = view === "activity";
    const st = await api("/api/state" + (wantLogs ? "?logs=1" : ""));
    if (st.ok === false) throw new Error("forbidden");
    failures = 0;
    S = st;
    render(wantLogs);
  } catch (e) {
    if (++failures >= 3) {
      const p = $("statePill");
      p.className = "pill error"; p.textContent = "DotGesture is closed";
      streamOn = null;
    }
  }
  setTimeout(poll, document.hidden ? 1000 : 200);
}

let faceResultShown = null;
function renderFace() {
  const f = S.face; if (!f) return;
  const box = $("faceLock");
  box.disabled = !f.enrolled || !f.available;
  if (fresh(box)) box.checked = !!S.settings.face_lock && f.enrolled;
  $("faceTeach").disabled = !f.available || f.teaching != null;
  $("faceTeach").textContent = f.teaching != null ? `Look at the camera… ${Math.ceil(f.teaching)}` : "Add face";
  const people = f.people || [];
  const key = people.join("|");
  if ($("facePeople").dataset.key !== key) {
    $("facePeople").dataset.key = key;
    $("facePeople").innerHTML = people.map((n) => `<li><span>${esc(n)}</span><button class="btn ghost small" data-forget="${esc(n)}">Remove</button></li>`).join("");
  }
  $("faceInfo").textContent = !f.available ? "The face models are missing from this install."
    : !f.enrolled ? "Add your face first: type a name, sit alone in front of the camera with some light on you, press Add face."
    : S.settings.face_lock ? (f.locked ? "Locked right now: no added person is in view." : "On. Only added people's hands are followed.")
    : "Turn the switch on to let only these people use gestures. To add someone, type their name and have them sit alone in front of the camera.";
  if (f.result && f.result !== faceResultShown && JSON.stringify(f.result) !== JSON.stringify(faceResultShown)) {
    faceResultShown = f.result; toast(f.result.msg);
  }
}
$("faceLock").addEventListener("change", (e) => { touched.set(e.target, Date.now()); setSettings({ face_lock: e.target.checked }); });
$("faceTeach").onclick = async () => {
  const name = $("faceName").value.trim() || "Me";
  if ((S.face.people || []).includes(name) && !confirm(`${name} is already added. Replace their face?`)) return;
  const r = await api("/api/face/teach", { name });
  if (r && r.ok === false) toast(r.error); else $("faceName").value = "";
};
$("facePeople").addEventListener("click", (e) => {
  const n = e.target.dataset.forget; if (!n) return;
  const last = (S.face.people || []).length === 1;
  if (confirm(`Remove ${n}'s face?` + (last ? " It's the last one, so Face lock turns off." : ""))) api("/api/face/forget", { name: n });
});

function render(withLogs) {
  if (S.app && S.app !== "-") seenApps.add(S.app.replace(" (default)", ""));
  renderStatus();
  renderSettings();
  if (S.version !== lastVersion) {
    lastVersion = S.version;
    renderProfiles(); renderCustom();
  }
  renderCheat();
  renderTeach();
  renderFace();
  if (withLogs && S.log_count !== lastLogCount) {
    lastLogCount = S.log_count;
    $("log").textContent = (S.logs || []).join("\n") || "Nothing yet.";
  }
  syncStream();
}

function renderStatus() {
  const p = $("statePill");
  if (S.error) { p.className = "pill error"; p.textContent = "Camera problem"; }
  else if (!S.running) { p.className = "pill"; p.textContent = "Camera off"; }
  else if (S.paused) { p.className = "pill warn"; p.textContent = "Paused"; }
  else if (S.face && S.face.locked) { p.className = "pill warn"; p.textContent = "Locked: not you"; }
  else { p.className = "pill ok"; p.textContent = S.hand ? "Watching your hand" : "Watching"; }
  $("camBtn").textContent = S.running ? "Stop camera" : "Start camera";
  $("pauseBtn").textContent = S.paused ? "Resume" : "Pause";
  $("pauseBtn").disabled = !S.running;

  const empty = $("stageEmpty");
  if (!S.running || S.error) {
    empty.classList.add("on");
    $("stageMsg").textContent = S.error || "Camera is off. Gestures need the camera.";
    $("stageBtn").textContent = "Turn camera on"; $("stageBtn").dataset.act = "camera";
  } else if (!S.settings.show_preview) {
    empty.classList.add("on");
    $("stageMsg").textContent = "Picture hidden to save battery — gestures still work.";
    $("stageBtn").textContent = "Show picture"; $("stageBtn").dataset.act = "preview";
  } else empty.classList.remove("on");

  const chip = $("gestureChip");
  const g = S.gesture;
  chip.textContent = !S.running ? "Camera off" : S.paused ? "Paused" : S.face && S.face.locked ? "🔒 Locked: your face isn't in view" : g !== "-" ? `${GLYPH[g] || "★"}  ${gname(g)}` : S.hand ? "Hand seen" : "No hand in view";
  chip.classList.toggle("active", S.running && !S.paused && g !== "-");
  const app = S.app || "-";
  $("profileChip").textContent = app === "-" || app.includes("(default)") ? "All apps" : "Set: " + appName(app);
  $("profileChip").style.display = S.running ? "" : "none";
  $("speedChip").textContent = S.running ? `${Math.round(S.fps)} fps · ${S.latency} ms` : "";
  $("speedChip").style.display = S.running ? "" : "none";
  $("pausedVeil").classList.toggle("on", S.running && S.paused);
}

$("camBtn").onclick = () => api("/api/camera", { on: !S.running });
$("pauseBtn").onclick = () => api("/api/pause", {});
$("quitBtn").onclick = () => {
  if (confirm("Quit DotGesture? Gesture control stops until you open it again.")) api("/api/quit", {});
};
$("veilResume").onclick = () => api("/api/pause", { paused: false });
$("stageBtn").onclick = (e) => {
  if (e.target.dataset.act === "preview") setSettings({ show_preview: true });
  else api("/api/camera", { on: true });
};

/* ------------------------------------------------------------------ settings */
const touched = new Map(); // input -> time it was last changed by the user (don't overwrite while dragging)
let pending = {}, sendTimer;
function setSettings(values, now = false) {
  Object.assign(pending, values);
  Object.assign(S.settings, values);
  clearTimeout(sendTimer);
  sendTimer = setTimeout(async () => {
    const v = pending; pending = {};
    const r = await api("/api/settings", { values: v });
    if (r.ok === false) toast("Couldn't save: " + (r.error || "unknown error"), true);
  }, now ? 0 : 220);
}
const VIRTUAL = {
  steadiness: { get: (s) => Math.round(((2.2 - s.smoothing) / 0.2) * 2) / 2,
    set: (v) => ({ smoothing: +(2.2 - 0.2 * v).toFixed(2), pointer_jitter: +(0.0055 + 0.0025 * v).toFixed(4) }) },
  pinch: { get: (s) => s.pinch_on, set: (v) => ({ pinch_on: +v.toFixed(2), pinch_off: +(v + 0.12).toFixed(2) }) },
};
const FORMAT = {
  sensitivity: (v) => v.toFixed(1) + "×", acceleration: (v) => v.toFixed(1), steadiness: (v) => v.toFixed(1),
  pinch_on: (v) => v.toFixed(2), hold_ms: (v) => (v / 1000).toFixed(1) + " s", swipe_distance: (v) => Math.round(v * 100) + "%",
};
function paintRange(el) {
  const p = ((el.value - el.min) / (el.max - el.min)) * 100;
  el.style.setProperty("--p", p + "%");
}
function showOut(key, v) {
  $$(`[data-out="${key}"]`).forEach((o) => (o.textContent = FORMAT[key] ? FORMAT[key](+v) : v));
}

$$("[data-setting]").forEach((el) => {
  const key = el.dataset.setting;
  el.addEventListener(el.type === "checkbox" ? "change" : "input", () => {
    touched.set(el, Date.now());
    const v = el.type === "checkbox" ? el.checked : +el.value;
    if (el.type === "range") { paintRange(el); showOut(key, v); }
    // mirror the same setting elsewhere on the page right away
    $$(`[data-setting="${key}"]`).forEach((o) => { if (o !== el) { if (o.type === "checkbox") o.checked = v; else { o.value = v; paintRange(o); } } });
    setSettings({ [key]: v });
    if (key === "show_preview") syncStream();
  });
});
$$("[data-virtual]").forEach((el) => {
  const key = el.dataset.virtual;
  el.addEventListener("input", () => {
    touched.set(el, Date.now());
    paintRange(el);
    const vals = VIRTUAL[key].set(+el.value);
    showOut(key === "pinch" ? "pinch_on" : key, +el.value);
    setSettings(vals);
  });
});
$$("#responseSeg button").forEach((b) => b.addEventListener("click", () => {
  const f = +b.dataset.frames;
  setSettings({ stable_frames: f, release_frames: f }, true);
  $$("#responseSeg button").forEach((x) => x.classList.toggle("on", x === b));
}));
$("resetSettings").onclick = async () => {
  if (!confirm("Put all settings back to the defaults?\nYour gestures and what they do are kept.")) return;
  await api("/api/settings/reset", {});
  touched.clear(); toast("Settings restored");
};

function fresh(el) { return Date.now() - (touched.get(el) || 0) > 1500 && document.activeElement !== el; }
function renderSettings() {
  const s = S.settings;
  $$("[data-setting]").forEach((el) => {
    if (!fresh(el)) return;
    const v = s[el.dataset.setting];
    if (el.type === "checkbox") el.checked = !!v;
    else { el.value = v; paintRange(el); showOut(el.dataset.setting, v); }
  });
  $$("[data-virtual]").forEach((el) => {
    if (!fresh(el)) return;
    const key = el.dataset.virtual, v = VIRTUAL[key].get(s);
    el.value = v; paintRange(el); showOut(key === "pinch" ? "pinch_on" : key, v);
  });
  const frames = [2, 4, 6].reduce((a, b) => (Math.abs(b - s.stable_frames) < Math.abs(a - s.stable_frames) ? b : a));
  $$("#responseSeg button").forEach((b) => b.classList.toggle("on", +b.dataset.frames === frames));
  renderAdvanced();
}

const ADV = [
  ["pointer_mode", "Pointer mode (trackpad or absolute)", "text"],
  ["precision", "Precision when moving slowly (0 = off, 0.8 = very fine)"],
  ["smoothing", "Smoothing when slow (higher = snappier)"], ["responsiveness", "Snappiness when fast"],
  ["pointer_jitter", "Shake filter"], ["finger_weight", "Fingertip share of cursor steering (0–1)"], ["pointer_grace_ms", "Keep tracking through dropouts (ms)", "int"],
  ["click_frames", "Frames before a pinch clicks", "int"], ["click_rollback_ms", "Click where the cursor was (ms ago)", "int"],
  ["drag_start", "Hand movement that starts a drag"], ["drag_hold_ms", "Or hold the pinch this long to drag (ms)", "int"], ["double_tap_ms", "Second tap within this long = double-click (ms)", "int"],
  ["pinch_on", "Pinch closes below"], ["pinch_off", "Pinch opens above"],
  ["stable_frames", "Frames before a gesture counts", "int"], ["release_frames", "Frames before a gesture ends", "int"],
  ["repeat_ms", "Repeat interval (ms)", "int"], ["custom_threshold", "Taught-gesture strictness (lower = stricter)"],
  ["scroll_speed", "Scroll speed"], ["swipe_window_ms", "Swipe time limit (ms)", "int"],
  ["swipe_cooldown_ms", "Gap between swipes (ms)", "int"],
  ["box_left", "Absolute mode box: left"], ["box_right", "Absolute mode box: right"],
  ["box_top", "Absolute mode box: top"], ["box_bottom", "Absolute mode box: bottom"],
  ["camera_index", "Camera number (restart the camera after)", "int"], ["idle_fps", "Frames/second with no hand", "int"],
];
let advBuilt = false;
function renderAdvanced() {
  const grid = $("advGrid");
  if (!advBuilt) {
    advBuilt = true;
    grid.innerHTML = ADV.map(([k, label, t]) =>
      `<label>${esc(label)}<input data-adv="${k}" type="${t === "text" ? "text" : "number"}" step="any"></label>`).join("");
    $$("[data-adv]", grid).forEach((el) => el.addEventListener("change", () => {
      const k = el.dataset.adv, t = (ADV.find((a) => a[0] === k) || [])[2];
      let v = el.value.trim();
      if (t === "text") {
        if (!["trackpad", "absolute"].includes(v)) { toast("Pointer mode must be trackpad or absolute", true); return; }
      } else {
        v = Number(v);
        if (!isFinite(v) || el.value.trim() === "") { toast("That needs to be a number", true); return; }
        if (t === "int") v = Math.round(v);
      }
      touched.set(el, Date.now());
      setSettings({ [k]: v }, true);
      toast("Saved");
    }));
  }
  $$("[data-adv]", grid).forEach((el) => { if (fresh(el)) el.value = S.settings[el.dataset.adv]; });
}

/* ------------------------------------------------------------------ gestures (profiles) */
let profile = "default";
function renderProfiles() {
  const profs = Object.keys(S.profiles);
  if (!profs.includes(profile)) profile = "default";
  const order = ["default", ...profs.filter((p) => p !== "default").sort((a, b) => appName(a).localeCompare(appName(b)))];
  $("profileTabs").innerHTML = order.map((p) =>
    `<button class="tab${p === profile ? " on" : ""}" data-p="${esc(p)}">${esc(profLabel(p))}</button>`).join("")
    + `<button class="tab add" id="addSet">+ For one app</button>`;
  $$("#profileTabs .tab[data-p]").forEach((b) => (b.onclick = () => { profile = b.dataset.p; renderProfiles(); }));
  $("addSet").onclick = openNewSet;
  $("profileNote").innerHTML = profile === "default"
    ? "Used in every program, unless that program has its own set."
    : `Only inside ${esc(appName(profile))}. Gestures not listed here do what they do in All apps. `
      + `<button class="btn ghost danger" id="delSet" style="padding:2px 10px;margin-left:6px">Remove this set</button>`;
  if ($("delSet")) $("delSet").onclick = async () => {
    if (!confirm(`Remove the gesture set for ${appName(profile)}?`)) return;
    await api("/api/profile/delete", { name: profile }); profile = "default"; refreshSoon();
  };
  const list = S.profiles[profile] || [];
  $("mappingList").innerHTML = list.length ? list.map((m, i) => itemHtml(m, i)).join("")
    : `<p class="empty-note">Nothing here yet. Press <b>+ Add</b> to choose a gesture for ${esc(profLabel(profile))}.</p>`;
  $$("#mappingList .item").forEach((el) => (el.onclick = () => openEditor(profile, +el.dataset.i)));
}
function itemHtml(m, i) {
  return `<button class="item${m.action === "none" ? " off" : ""}" data-i="${i}">
    <span class="glyph">${GLYPH[m.gesture] || "★"}</span>
    <span class="txt"><div class="g">${esc(gname(m.gesture))}</div><div class="a">${esc(describe(m))}</div></span>
    <span class="when">${esc(describeWhen(m))}</span></button>`;
}
$("addMapping").onclick = () => openEditor(profile, null);

function renderCheat() {
  const app = (S.app || "-").replace(" (default)", "");
  const merged = {};
  for (const m of S.profiles.default || []) merged[m.gesture] = m;
  if (app !== "-" && S.profiles[app]) for (const m of S.profiles[app]) merged[m.gesture] = m;
  const key = JSON.stringify([merged, S.gesture]);
  if (key === renderCheat.last) return;
  renderCheat.last = key;
  const rows = Object.values(merged).filter((m) => m.action !== "none");
  $("cheat").innerHTML = rows.map((m) => `<div class="${m.gesture === S.gesture ? "now" : ""}"><b>${GLYPH[m.gesture] || "★"} ${esc(gname(m.gesture))}</b><span>${esc(describe(m))}</span></div>`).join("")
    || `<p class="hint">No gestures set up.</p>`;
}

/* ------------------------------------------------------------------ editor */
const ed = { profile: "default", index: null, m: null, picked: null };
function openEditor(prof, index, gesture) {
  const lst = S.profiles[prof] || [];
  if (index == null && gesture) { const k = lst.findIndex((x) => x.gesture === gesture); if (k >= 0) index = k; }
  ed.profile = prof; ed.index = index;
  ed.m = index != null ? { ...lst[index] } : { gesture: gesture || firstFreeGesture(lst), trigger: "tap", action: "hotkey", value: "" };
  ed.picked = ed.m.action === "launch" && ed.m.label ? { label: ed.m.label, value: ed.m.value } : null;
  $("edTitle").textContent = (index != null ? "Change gesture" : "New gesture") + (prof === "default" ? "" : ` · ${appName(prof)}`);
  const all = [...META.builtin, ...META.swipes, ...Object.keys(S.custom).sort()];
  $("edGesture").innerHTML =
    `<optgroup label="Hand shapes">${META.builtin.map(opt).join("")}</optgroup>`
    + `<optgroup label="Swipes">${META.swipes.map(opt).join("")}</optgroup>`
    + (Object.keys(S.custom).length ? `<optgroup label="Taught by you">${Object.keys(S.custom).sort().map(opt).join("")}</optgroup>` : "");
  $("edGesture").value = all.includes(ed.m.gesture) ? ed.m.gesture : all[0];
  $("edActions").innerHTML = ACTIONS.map(([k, l, h]) => `<button type="button" class="tile" data-a="${k}"><b>${l}</b><small>${h}</small></button>`).join("");
  $$("#edActions .tile").forEach((t) => (t.onclick = () => { readDetail(); ed.m.action = t.dataset.a; if (ed.m.action !== "launch") ed.picked = null; ed.m.value = ""; edSync(true); }));
  $("edHold").value = ((ed.m.hold_ms ?? S.settings.hold_ms) / 1000).toFixed(1);
  $("edDelete").style.display = index != null ? "" : "none";
  $("edError").textContent = "";
  edSync(true);
  $("editor").showModal();
}
const opt = (g) => `<option value="${esc(g)}">${esc((GLYPH[g] ? GLYPH[g] + "  " : "★  ") + gname(g).replace(/^★ /, ""))}</option>`;
function firstFreeGesture(lst) {
  const used = new Set(lst.map((m) => m.gesture));
  return [...META.builtin, ...META.swipes].find((g) => !used.has(g) && !["point", "L"].includes(g)) || "fist";
}
$("edGesture").onchange = () => { ed.m.gesture = $("edGesture").value; edSync(false); };

function edSync(rebuildDetail) {
  const a = ed.m.action, g = $("edGesture").value;
  $("edGestureHelp").textContent = META.help[g] || "Your own taught gesture";
  $$("#edActions .tile").forEach((t) => t.classList.toggle("on", t.dataset.a === a));
  if (rebuildDetail) buildDetail();
  const cont = CONTINUOUS.includes(a);
  $("edWhenField").style.display = a === "none" ? "none" : "";
  $("edWhen").style.display = cont ? "none" : "";
  $("edContNote").style.display = cont ? "" : "none";
  const t = ed.m.trigger || "tap";
  $$("#edWhen button").forEach((b) => b.classList.toggle("on", b.dataset.t === t));
  $("edHoldRow").style.display = !cont && t === "hold" ? "" : "none";
  $("edTry").style.display = ["hotkey", "type", "launch"].includes(a) ? "" : "none";
}
$$("#edWhen button").forEach((b) => (b.onclick = () => { ed.m.trigger = b.dataset.t; edSync(false); }));

function buildDetail() {
  const a = ed.m.action, v = ed.m.value || "", d = $("edDetail");
  if (a === "hotkey" || a === "key_hold") {
    d.innerHTML = `<div class="field"><span>Keys</span>
      <input type="text" id="edVal" list="keyList" placeholder="e.g. ctrl+shift+t" value="${esc(v)}">
      <datalist id="keyList">${META.hotkeys.map((k) => `<option value="${esc(k)}">${esc(prettyKeys(k))}</option>`).join("")}</datalist>
      <p class="hint" id="edKeysPretty"></p>
      <div class="presets">${KEY_CHIPS.map((k) => `<button type="button" data-k="${esc(k)}">${esc(prettyKeys(k))}</button>`).join("")}</div></div>`;
    const inp = $("edVal");
    const pretty = () => ($("edKeysPretty").textContent = inp.value.trim() ? "Presses: " + prettyKeys(inp.value) : "Pick one below or type keys joined with +  (ctrl, alt, shift, win, a–z, f1–f12…)");
    inp.oninput = pretty; pretty();
    $$(".presets button", d).forEach((b) => (b.onclick = () => { inp.value = b.dataset.k; pretty(); }));
  } else if (a === "mouse") {
    d.innerHTML = `<div class="field"><span>Button</span><div class="seg" id="edMouse">${MOUSE.map(([k, l]) =>
      `<button type="button" data-m="${k}">${esc(l)}</button>`).join("")}</div></div>`;
    if (!MOUSE.some(([k]) => k === v)) ed.m.value = "left:click";
    const paint = () => $$("#edMouse button").forEach((b) => b.classList.toggle("on", b.dataset.m === ed.m.value));
    $$("#edMouse button").forEach((b) => (b.onclick = () => { ed.m.value = b.dataset.m; paint(); }));
    paint();
  } else if (a === "type") {
    d.innerHTML = `<div class="field"><span>Text to type</span><input type="text" id="edVal" value="${esc(v)}" placeholder="e.g. Thanks, talk soon!"></div>`;
  } else if (a === "launch") {
    d.innerHTML = `<div class="field"><span>What to open</span>
      <div class="picked" id="edPicked"><b id="edPickedName"></b><button type="button" class="btn primary" id="edPickApp">Pick an app…</button></div>
      <p class="hint" style="margin-top:6px">…or type a website, file or folder:</p>
      <input type="text" id="edVal" value="${esc(ed.picked ? "" : v)}" placeholder="https://youtube.com  ·  notepad  ·  C:\\Users\\you\\Downloads"></div>`;
    const showPicked = () => {
      const typed = $("edVal").value.trim();
      const name = ed.picked && !typed ? "✓ Opens " + ed.picked.label : typed ? "Opens: " + typed : "Nothing chosen yet";
      $("edPickedName").textContent = name;
      $("edPicked").classList.toggle("set", !!(ed.picked || typed));
    };
    $("edVal").oninput = () => { if ($("edVal").value.trim()) ed.picked = null; showPicked(); };
    $("edPickApp").onclick = () => openPicker((app) => { ed.picked = { label: app.name, value: app.target }; $("edVal").value = ""; showPicked(); });
    showPicked();
  } else if (a === "app_switch") {
    d.innerHTML = `<p class="hint">Hold the gesture still for half a second: every open app is shown, with your previous app selected. Slide your hand left or right to move the selection, then close your hand into a fist to switch to it. Take your hand out of view to cancel. A quick sweep of the hand is still a swipe.</p>`;
  } else if (a === "scroll") {
    d.innerHTML = `<p class="hint">While you hold the gesture, move your hand up or down to scroll.</p>`;
  } else if (a === "pause") {
    d.innerHTML = `<p class="hint">Everything stops until you make this gesture again (or press Resume). A hold of 1.5 s avoids pausing by accident.</p>`;
  } else if (a === "none") {
    d.innerHTML = `<p class="hint">The gesture does nothing${ed.profile === "default" ? "" : " in " + esc(appName(ed.profile))}.</p>`;
  } else d.innerHTML = "";
}
function readDetail() {
  const inp = $("edVal");
  if (ed.m.action === "launch") ed.m.value = ed.picked && !(inp?.value.trim()) ? ed.picked.value : (inp?.value.trim() || "");
  else if (inp) ed.m.value = inp.value.trim();
}
function buildMapping() {
  readDetail();
  const a = ed.m.action, out = { gesture: $("edGesture").value, action: a,
    trigger: CONTINUOUS.includes(a) || a === "none" ? "tap" : (ed.m.trigger || "tap"),
    value: ["hotkey", "key_hold", "mouse", "type", "launch"].includes(a) ? ed.m.value : "" };
  if (a === "launch" && ed.picked && out.value === ed.picked.value) out.label = ed.picked.label;
  if (["hotkey", "key_hold", "type", "launch"].includes(a) && !out.value) return { error: a === "launch" ? "Pick an app or type what to open." : "Fill in what it should do first." };
  if (out.trigger === "hold") {
    const s = parseFloat($("edHold").value);
    if (!(s >= 0.2 && s <= 5)) return { error: "Hold time must be between 0.2 and 5 seconds." };
    out.hold_ms = Math.round(s * 1000);
  }
  return { m: out };
}
$("edSave").onclick = async () => {
  const r = buildMapping();
  if (r.error) { $("edError").textContent = r.error; return; }
  const lst = S.profiles[ed.profile] || [];
  const dup = lst.findIndex((x, k) => x.gesture === r.m.gesture && k !== ed.index);
  if (dup >= 0 && !confirm(`${gname(r.m.gesture)} already does “${describe(lst[dup])}” here. Replace it?`)) return;
  const res = await api("/api/mapping/save", { profile: ed.profile, index: ed.index, mapping: r.m });
  if (res.ok === false) { $("edError").textContent = res.error || "Couldn't save"; return; }
  $("editor").close(); toast("Saved — " + gname(r.m.gesture) + " → " + describe(r.m)); refreshSoon();
};
$("edDelete").onclick = async () => {
  if (!confirm("Remove this gesture's action?")) return;
  await api("/api/mapping/delete", { profile: ed.profile, index: ed.index });
  $("editor").close(); toast("Removed"); refreshSoon();
};
$("edTry").onclick = async () => {
  const r = buildMapping();
  if (r.error) { $("edError").textContent = r.error; return; }
  await api("/api/try", { mapping: r.m });
  toast("Running it in 2 s — click the window you want it in");
};
$("edCancel").onclick = () => $("editor").close();

/* ------------------------------------------------------------------ app picker */
let appsCache = null, pickCb = null, pickSel = 0;
async function openPicker(cb) {
  pickCb = cb; $("pickQ").value = ""; pickSel = 0;
  $("picker").showModal(); $("pickQ").focus();
  if (!appsCache) {
    $("pickList").innerHTML = `<p class="hint">Loading your apps…</p>`;
    appsCache = await api("/api/apps");
    if (!Array.isArray(appsCache)) appsCache = [];
  }
  fillPicker();
}
function pickMatches() {
  const q = $("pickQ").value.trim().toLowerCase();
  return appsCache.filter((a) => !q || a.name.toLowerCase().includes(q));
}
function fillPicker() {
  const list = pickMatches();
  pickSel = Math.min(pickSel, Math.max(list.length - 1, 0));
  $("pickList").innerHTML = list.length ? list.map((a, i) => `<button type="button" data-i="${i}" class="${i === pickSel ? "sel" : ""}">${esc(a.name)}</button>`).join("")
    : `<p class="hint">${appsCache.length ? "No app with that name." : "Couldn't read the app list. Type the app's name instead."}</p>`;
  $$("#pickList button").forEach((b) => (b.onclick = () => choosePick(list[+b.dataset.i])));
}
function choosePick(app) { if (!app) return; $("picker").close(); pickCb && pickCb(app); }
$("pickQ").oninput = () => { pickSel = 0; fillPicker(); };
$("pickQ").onkeydown = (e) => {
  const list = pickMatches();
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault(); pickSel = Math.max(0, Math.min(list.length - 1, pickSel + (e.key === "ArrowDown" ? 1 : -1))); fillPicker();
    $("pickList").querySelector(".sel")?.scrollIntoView({ block: "nearest" });
  } else if (e.key === "Enter") { e.preventDefault(); choosePick(list[pickSel]); }
};
$("pickCancel").onclick = () => $("picker").close();

/* ------------------------------------------------------------------ new app set */
function openNewSet() {
  const have = new Set(Object.keys(S.profiles));
  const recent = [...seenApps].filter((a) => !have.has(a) && a !== "-" && a !== "msedge.exe" && a !== "pythonw.exe");
  const sugg = SUGGESTED_APPS.filter((a) => !have.has(a) && !recent.includes(a));
  $("setApp").innerHTML = `<option value="">Choose a program…</option>`
    + (recent.length ? `<optgroup label="Used just now">${recent.map((a) => `<option value="${esc(a)}">${esc(appName(a))} (${esc(a)})</option>`).join("")}</optgroup>` : "")
    + `<optgroup label="Common">${sugg.map((a) => `<option value="${esc(a)}">${esc(appName(a))}</option>`).join("")}</optgroup>`;
  $("setName").value = ""; $("setError").textContent = "";
  $("newSet").showModal();
}
$("setApp").onchange = () => ($("setName").value = "");
$("setCancel").onclick = () => $("newSet").close();
$("setSave").onclick = async () => {
  const name = $("setName").value.trim() || $("setApp").value;
  if (!name) { $("setError").textContent = "Choose a program or type its name."; return; }
  const r = await api("/api/profile/add", { name });
  if (r.ok === false) { $("setError").textContent = r.error; return; }
  $("newSet").close(); profile = r.name; lastVersion = -1; toast(`Made a set for ${appName(r.name)} — now add gestures to it`);
  refreshSoon();
};

/* ------------------------------------------------------------------ teaching */
let teaching = null, lastResultKey = null;
$("recBtn").onclick = async () => {
  const name = $("teachName").value.trim().toLowerCase().replace(/\s+/g, "_");
  if (!name) { recMsg("Type a name in step 1 first.", "bad"); $("teachName").focus(); return; }
  if (S.custom[name] && !confirm(`Record “${name}” again? The old recording is replaced.`)) return;
  const r = await api("/api/teach", { name });
  if (r.ok === false) { recMsg(r.error, "bad"); return; }
  teaching = r.name; $("teachName").value = r.name; $("teachAction").disabled = true;
  lastResultKey = JSON.stringify(S.result);
};
function recMsg(text, cls = "") { const m = $("recMsg"); m.textContent = text; m.className = "hint " + cls; }
function setStep(n) { $$("#view-teach .step").forEach((s, i) => { s.classList.toggle("done", i < n); s.classList.toggle("active", i === n); }); }

function renderTeach() {
  const r = S.recording, bar = $("recBar");
  if (r) {
    $("recBtn").disabled = true;
    bar.classList.add("on"); bar.classList.toggle("ready", r.phase === "ready");
    bar.firstElementChild.style.width = (r.phase === "ready" ? (1 - r.left / 2) : (1 - r.left / 3)) * 100 + "%";
    recMsg(r.phase === "ready" ? `Get ready… make the shape (${Math.ceil(r.left)})` : `Recording — hold it, tilt slightly (${r.left.toFixed(1)} s)`, "live");
    setStep(1);
    return;
  }
  $("recBtn").disabled = false; bar.classList.remove("on");
  const key = JSON.stringify(S.result);
  if (teaching && key !== lastResultKey && S.result) {
    lastResultKey = key;
    const res = S.result;
    if (res.ok) {
      let msg = `✓ Learned “${res.name}”. Now choose what it does.`;
      if (res.clash) msg += ` (It looks like the built-in ${gname(res.clash)}; yours wins while it exists.)`;
      recMsg(msg, "good"); $("teachAction").disabled = false; setStep(2);
      const has = (S.profiles.default || []).some((m) => m.gesture === res.name);
      if (!has) setTimeout(() => openEditor("default", null, res.name), 450);
    } else { recMsg("✗ " + res.msg, "bad"); setStep(1); }
  } else if (!teaching) setStep($("teachName").value.trim() ? 1 : 0);
}
$("teachName").oninput = () => { if (!teaching) setStep($("teachName").value.trim() ? 1 : 0); };
$("teachAction").onclick = () => teaching && openEditor("default", null, teaching);

function renderCustom() {
  const names = Object.keys(S.custom).sort();
  const maps = Object.fromEntries((S.profiles.default || []).map((m) => [m.gesture, m]));
  $("customList").innerHTML = names.length ? names.map((n) => `<div class="item" data-n="${esc(n)}">
      <span class="glyph">★</span>
      <span class="txt"><div class="g">${esc(n.replace(/_/g, " "))}</div><div class="a">${maps[n] ? esc(describe(maps[n])) : "Does nothing yet"}</div></span>
      <button class="btn" data-do="action">${maps[n] ? "Change" : "Choose action"}</button>
      <button class="btn ghost" data-do="again" title="Record it again">↻</button>
      <button class="btn ghost danger" data-do="del" title="Delete">✕</button></div>`).join("")
    : `<p class="empty-note">You haven't taught any gestures yet. Follow the three steps above.</p>`;
  $$("#customList .item").forEach((el) => {
    const n = el.dataset.n;
    el.querySelector('[data-do="action"]').onclick = () => openEditor("default", null, n);
    el.querySelector('[data-do="again"]').onclick = () => { $("teachName").value = n; $("recBtn").click(); window.scrollTo(0, 0); };
    el.querySelector('[data-do="del"]').onclick = async () => {
      if (!confirm(`Delete “${n}” and what it does?`)) return;
      await api("/api/custom/delete", { name: n }); toast("Deleted " + n); refreshSoon();
    };
  });
  $("builtinRef").innerHTML = [...META.builtin, ...META.swipes].map((g) =>
    `<div><b>${GLYPH[g] || ""} ${esc(gname(g))}</b><br><span>${esc(META.help[g] || "")}</span></div>`).join("");
}

function refreshSoon() { lastVersion = -1; }

/* ------------------------------------------------------------------ keyboard */
document.addEventListener("keydown", (e) => {
  if (e.target.matches("input, select, textarea") || document.querySelector("dialog[open]")) return;
  const n = { 1: "live", 2: "gestures", 3: "teach", 4: "settings", 5: "activity" }[e.key];
  if (n && !e.ctrlKey && !e.altKey) go(n);
});

/* ------------------------------------------------------------------ start */
(async () => {
  try { META = await api("/api/meta"); } catch { META = null; }
  if (!META || META.ok === false) {
    $("statePill").className = "pill error"; $("statePill").textContent = "Can't reach DotGesture";
    return;
  }
  poll();
})();
