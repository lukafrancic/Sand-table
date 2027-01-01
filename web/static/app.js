"use strict";

const TABLE_RADIUS_MM = 251;
const POLL_MS = 500;

const state = {
  patterns: [],
  selected: null,        // pattern object
  values: {},            // current parameter values
  seed: 1,
  preview: null,         // {points, seconds, ...} of the selected pattern
  trail: [],             // drawn points from the simulator
  trailEpoch: null,
  thumbs: {},            // id -> preview points for the gallery
  status: null,
  led: null,             // LED settings
};

const $ = (sel) => document.querySelector(sel);

// ---------------------------------------------------------------- helpers
async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
    body: options.body ? JSON.stringify(options.body) : undefined,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const j = await res.json();
      detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
    } catch (_) { /* keep statusText */ }
    throw new Error(detail);
  }
  return res.json();
}

let toastTimer;
function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = "toast" + (isError ? " error" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (el.hidden = true), isError ? 5000 : 2500);
}

function debounce(fn, ms) {
  let t;
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms); };
}

function formatDuration(sec) {
  sec = Math.round(sec);
  if (sec < 60) return `${sec} s`;
  const m = Math.floor(sec / 60);
  if (m < 60) return `${m} min ${sec % 60} s`;
  return `${Math.floor(m / 60)} h ${m % 60} min`;
}

/** Size a canvas to its CSS size and device pixel ratio. Returns 2d context. */
function fitCanvas(canvas) {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.round(canvas.clientWidth * dpr);
  const h = Math.round(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return ctx;
}

function strokePath(ctx, pts, toPx) {
  if (!pts || pts.length < 2) return;
  ctx.beginPath();
  pts.forEach(([x, y], i) => {
    const [px, py] = toPx(x, y);
    i ? ctx.lineTo(px, py) : ctx.moveTo(px, py);
  });
  ctx.stroke();
}

// ---------------------------------------------------------------- table view
// The drawing is shown like grooves in sand: light ridges with a darker
// middle, painted in drawing order so that newer lines bury older ones.
const GROOVE_MM = 10;
const MIDDLE_MM = 6;
const SAND_STYLES = {
  trail: { edge: "#edd08f", middle: "#6b5126" },
  preview: { edge: "#93dccd", middle: "#1e574d" },
};

// painting thousands of segments is slow, so each drawing is kept on its own
// canvas and only new segments are added to it
const makeLayer = () =>
  ({ canvas: document.createElement("canvas"), points: null, size: 0, drawn: 0 });
const layers = { trail: makeLayer(), preview: makeLayer() };

function paintGroove(ctx, px, from, scale, style) {
  const edge = GROOVE_MM * scale;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  for (let i = from; i < px.length; i++) {
    ctx.strokeStyle = style.edge;
    ctx.lineWidth = edge;
    ctx.beginPath();
    ctx.moveTo(...px[i - 1]);
    ctx.lineTo(...px[i]);
    ctx.stroke();

    // the ridge just painted over the end of the previous middle: repaint
    // the middle far enough back to keep the groove continuous
    ctx.strokeStyle = style.middle;
    ctx.lineWidth = MIDDLE_MM * scale;
    ctx.beginPath();
    ctx.moveTo(...px[i]);
    for (let j = i - 1, length = 0; j >= 0 && length < edge; j--) {
      ctx.lineTo(...px[j]);
      length += Math.hypot(px[j + 1][0] - px[j][0], px[j + 1][1] - px[j][1]);
    }
    ctx.stroke();
  }
}

function drawLayer(target, layer, points, size, scale, style) {
  const dpr = window.devicePixelRatio || 1;
  const pixels = Math.round(size * dpr);
  if (layer.points !== points || layer.size !== pixels) {
    layer.canvas.width = layer.canvas.height = pixels;   // also clears it
    layer.points = points;
    layer.size = pixels;
    layer.px = [];
    layer.drawn = 0;
  }
  if (points.length > layer.drawn) {
    const c = size / 2;
    for (let i = layer.drawn; i < points.length; i++) {
      layer.px.push([c + points[i][0] * scale, c - points[i][1] * scale]);
    }
    const ctx = layer.canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    paintGroove(ctx, layer.px, Math.max(1, layer.drawn), scale, style);
    layer.drawn = points.length;
  }
  target.drawImage(layer.canvas, 0, 0, size, size);
}

function drawTable() {
  const canvas = $("#table");
  const ctx = fitCanvas(canvas);
  const size = canvas.clientWidth;
  const c = size / 2;
  const scale = (size / 2 - 14) / TABLE_RADIUS_MM;
  const toPx = (x, y) => [c + x * scale, c - y * scale];

  ctx.clearRect(0, 0, size, size);

  // sand
  const grad = ctx.createRadialGradient(c, c, 0, c, c, c);
  grad.addColorStop(0, "#3a3123");
  grad.addColorStop(1, "#2a2318");
  ctx.fillStyle = grad;
  ctx.beginPath();
  ctx.arc(c, c, TABLE_RADIUS_MM * scale, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = "#5a4a30";
  ctx.lineWidth = 2;
  ctx.stroke();

  // faint rings
  ctx.strokeStyle = "#ffffff10";
  ctx.lineWidth = 1;
  for (let r = 50; r < TABLE_RADIUS_MM; r += 50) {
    ctx.beginPath();
    ctx.arc(c, c, r * scale, 0, Math.PI * 2);
    ctx.stroke();
  }

  drawRing(ctx, c);

  ctx.lineJoin = "round";
  ctx.lineCap = "round";

  // what has been drawn, and on top of it what the preview would add
  if (state.trail.length) {
    drawLayer(ctx, layers.trail, state.trail, size, scale, SAND_STYLES.trail);
  }
  if (state.preview) {
    drawLayer(ctx, layers.preview, state.preview.points, size, scale,
              SAND_STYLES.preview);
  }

  // the ball
  const pos = state.status && state.status.position;
  if (pos) {
    const [px, py] = toPx(pos.x, pos.y);
    ctx.fillStyle = "#fff3d4";
    ctx.shadowColor = "#e3b866";
    ctx.shadowBlur = 12;
    ctx.beginPath();
    ctx.arc(px, py, 5, 0, Math.PI * 2);
    ctx.fill();
    ctx.shadowBlur = 0;
  }
}

// where the simulator pretends the strip is mounted, matches the default offset
const RING_MOUNT_DEG = -50;

function drawRing(ctx, c) {
  const led = state.status && state.status.led;
  if (!led) return;
  const hex = led.frame;
  const n = hex.length / 6;
  const step = (2 * Math.PI) / n;
  ctx.lineWidth = 6;
  ctx.lineCap = "butt";
  for (let i = 0; i < n; i++) {
    const a = i * step - (RING_MOUNT_DEG * Math.PI) / 180;
    ctx.strokeStyle = "#" + hex.substr(i * 6, 6);
    ctx.beginPath();
    ctx.arc(c, c, c - 5, -a - step, -a + 0.004);  // canvas y points down
    ctx.stroke();
  }
}

function drawThumb(canvas, points) {
  const ctx = fitCanvas(canvas);
  const size = canvas.clientWidth;
  const c = size / 2;
  const scale = (c - 2) / TABLE_RADIUS_MM;
  ctx.clearRect(0, 0, size, size);
  ctx.fillStyle = "#16130e";
  ctx.beginPath();
  ctx.arc(c, c, c - 1, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = "#e3b866";
  ctx.lineWidth = 1;
  ctx.lineJoin = "round";
  strokePath(ctx, points, (x, y) => [c + x * scale, c - y * scale]);
}

// ---------------------------------------------------------------- patterns
let activeTab = "parametric";

function showTab(tab) {
  activeTab = tab;
  document.querySelectorAll("[data-tab]").forEach((b) => {
    b.classList.toggle("on", b.dataset.tab === tab);
    b.setAttribute("aria-selected", String(b.dataset.tab === tab));
  });
  document.querySelectorAll(".tile").forEach((t) =>
    (t.hidden = t.dataset.source !== tab));
  $("#btn-new").hidden = tab !== "image";
  redrawThumbs();   // hidden canvases have no size to draw on
}

async function loadPatterns() {
  state.patterns = await api("/api/patterns");
  const gallery = $("#gallery");
  gallery.innerHTML = "";

  for (const p of state.patterns) {
    const tile = document.createElement("button");
    tile.className = "tile";
    tile.setAttribute("role", "option");
    tile.setAttribute("aria-selected", "false");
    tile.dataset.id = p.id;
    tile.dataset.source = p.source;
    tile.hidden = p.source !== activeTab;
    tile.innerHTML = `<canvas></canvas><span></span>`;
    tile.querySelector("span").textContent = p.label;
    tile.onclick = () => selectPattern(p.id);
    gallery.appendChild(tile);

    // thumbnails are drawn from the real path, loaded in the background
    api(`/api/patterns/${p.id}/preview`)
      .then((pv) => {
        state.thumbs[p.id] = pv.points;
        if (!tile.hidden) drawThumb(tile.querySelector("canvas"), pv.points);
      })
      .catch(() => {});
  }
  showTab(activeTab);
}

function selectPattern(id) {
  const p = state.patterns.find((x) => x.id === id);
  if (!p) return;
  state.selected = p;
  state.values = Object.fromEntries(p.params.map((q) => [q.name, q.default]));
  state.seed = randomSeed();
  state.preview = null;

  document.querySelectorAll(".tile").forEach((t) =>
    t.setAttribute("aria-selected", String(t.dataset.id === id)));

  $("#settings").hidden = false;
  $("#sel-title").textContent = p.label;
  $("#sel-desc").textContent = p.description;
  $("#btn-shuffle").hidden = !p.randomized;
  $("#btn-delete").hidden = !p.deletable;
  $("#upload").hidden = !p.upload;
  buildParams(p);
  clearPreview();
}

async function deleteSelected() {
  const p = state.selected;
  if (!p || !p.deletable || !confirm(`Delete the drawing "${p.label}"?`)) return;
  try {
    await api(`/api/drawings/${p.id}`, { method: "DELETE" });
    state.selected = null;
    clearPreview();
    $("#settings").hidden = true;
    await loadPatterns();
  } catch (err) {
    toast(err.message, true);
  }
}

function randomSeed() {
  return 1 + Math.floor(Math.random() * 2 ** 31);
}

function buildParams(p) {
  const box = $("#params");
  box.innerHTML = "";
  for (const q of p.params) {
    const row = document.createElement("div");
    if (q.when) Object.assign(row.dataset,
                              { when: q.when.name, equals: q.when.value });
    if (q.choices.length) {
      box.appendChild(buildChoice(row, q));
      continue;
    }
    row.innerHTML = `
      <div class="param-top">
        <label for="p-${q.name}-n"></label>
        <span class="param-num">
          <input type="number" id="p-${q.name}-n">
          <span class="unit"></span>
        </span>
      </div>
      <input type="range" id="p-${q.name}-r" aria-label="">`;
    row.querySelector("label").textContent = q.label;
    row.querySelector(".unit").textContent = q.unit;
    const num = row.querySelector("input[type=number]");
    const rng = row.querySelector("input[type=range]");
    rng.setAttribute("aria-label", q.label);
    for (const el of [num, rng]) {
      el.min = q.min; el.max = q.max; el.step = q.kind === "int" ? 1 : q.step;
      el.value = q.default;
    }
    rng.step = q.step;

    const set = (v) => {
      state.values[q.name] = v;
      num.value = v;
      rng.value = v;
      clearPreview();
    };
    rng.oninput = () => set(Number(rng.value));
    num.oninput = () => { if (num.value !== "") set(Number(num.value)); };
    box.appendChild(row);
  }
  showRelevantParams();
}

/** Hide settings that don't apply to the current choice. */
function showRelevantParams() {
  document.querySelectorAll("#params [data-when]").forEach((row) =>
    (row.hidden = state.values[row.dataset.when] !== Number(row.dataset.equals)));
}

function buildChoice(row, q) {
  row.innerHTML = `
    <div class="param-top"><label for="p-${q.name}"></label></div>
    <select id="p-${q.name}"></select>`;
  row.querySelector("label").textContent = q.label;
  const select = row.querySelector("select");
  for (const c of q.choices) select.add(new Option(c.label, c.value));
  select.value = q.default;
  select.onchange = () => {
    state.values[q.name] = Number(select.value);
    showRelevantParams();
    clearPreview();
  };
  return row;
}

let previewCounter = 0;

/** Forget the shown preview, it no longer matches the settings. */
function clearPreview() {
  previewCounter++;               // also drops a request still in flight
  state.preview = null;
  $("#estimate").textContent = "";
  // the picture stays on screen and follows the settings
  if (state.selected && state.selected.upload) refreshProcessed();
  drawTable();
}

function showEstimate() {
  const pv = state.preview;
  $("#estimate").textContent =
    `≈ ${formatDuration(pv.seconds)} at ${pv.speed} % speed`;
}

async function showPreview() {
  const p = state.selected;
  if (!p) return;
  clearPreview();
  const mine = previewCounter;
  $("#estimate").textContent = "Calculating…";
  try {
    const pv = await api(`/api/patterns/${p.id}/preview`, {
      method: "POST",
      body: { params: state.values, seed: state.seed },
    });
    if (mine !== previewCounter) return;  // settings changed meanwhile
    state.preview = pv;
    showEstimate();
  } catch (err) {
    if (mine !== previewCounter) return;
    $("#estimate").textContent = err.message;
  }
  drawTable();
}

/** The picture after framing and smoothing, as the line sees it. */
let processedCounter = 0;
const refreshProcessed = debounce(async () => {
  const mine = ++processedCounter;
  const res = await fetch("/api/image/processed", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ params: state.values }),
  });
  if (!res.ok) return;                   // keep the last good one
  const blob = await res.blob();
  if (mine !== processedCounter) return;
  const img = $("#processed");
  URL.revokeObjectURL(img.src);
  img.src = URL.createObjectURL(blob);
  $("#processed-box").hidden = false;
}, 250);

async function uploadImage(event) {
  const file = event.target.files[0];
  event.target.value = "";               // same file can be chosen again
  if (!file) return;
  try {
    const res = await fetch("/api/image", { method: "PUT", body: file });
    if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
    const pv = await api("/api/patterns/photo/preview");   // new thumbnail
    state.thumbs.photo = pv.points;
    redrawThumbs();
    showPreview();
  } catch (err) {
    toast(err.message, true);
  }
}

async function runSelected() {
  const p = state.selected;
  if (!p) return;
  try {
    await api(`/api/patterns/${p.id}/run`, {
      method: "POST",
      body: { params: state.values, seed: state.seed },
    });
    toast(`${p.label} added to the queue`);
    clearPreview();
    poll();
  } catch (err) {
    toast(err.message, true);
  }
}

// ---------------------------------------------------------------- status
async function poll() {
  try {
    const q = `?trail_since=${state.trail.length}` +
              (state.trailEpoch !== null ? `&trail_epoch=${state.trailEpoch}` : "");
    const st = await api("/api/status" + q);
    applyTrail(st.trail);
    state.status = st;
    renderStatus(st);
  } catch (err) {
    renderOffline();
  }
  drawTable();
}

function applyTrail(t) {
  if (!t) return;
  if (t.epoch !== state.trailEpoch || t.start !== state.trail.length) {
    state.trail = t.points;           // trail was reset or we are out of sync
  } else {
    for (const pt of t.points) state.trail.push(pt);
  }
  state.trailEpoch = t.epoch;
}

function setPill(el, text, cls) {
  el.textContent = text;
  el.className = "pill " + (cls || "");
}

function renderOffline() {
  setPill($("#pill-mode"), "server unreachable", "bad");
  setPill($("#pill-state"), "–");
}

function renderStatus(st) {
  const sim = st.simulated;
  setPill($("#pill-mode"), st.device.info, sim ? "sim" : "hw");

  let label = "Idle", cls = "";
  if (st.homing) { label = "Homing…"; cls = "ok"; }
  else if (!st.running) { label = "Paused"; }
  else if (st.busy || st.queue_depth > 0 || st.moving) { label = "Drawing"; cls = "ok"; }
  setPill($("#pill-state"), label, cls);

  $("#btn-start").classList.toggle("on", st.running);

  // speed: don't fight the user while they drag
  const speed = $("#speed");
  if (document.activeElement !== speed && !speedPending) {
    speed.value = st.speed;
    $("#speed-out").textContent = `${st.speed} %`;
  }

  $("#legend-trail").hidden = !sim;
  $("#btn-smooth").hidden = !sim;
  const pos = $("#position");
  pos.hidden = !st.position;
  if (st.position) {
    pos.textContent = `r ${st.position.r_mm.toFixed(1)} mm · φ ${st.position.phi_deg.toFixed(1)}°`;
  }

  const d = st.device;
  $("#device").textContent = d.ip ? `http://${d.ip}:${d.port}` : "";

  renderQueue(st.jobs);
  renderLedStatus(st);
}

function renderQueue(jobs) {
  const list = $("#queue");
  if (!jobs.length) {
    list.innerHTML = '<li class="muted">Nothing queued</li>';
    return;
  }
  list.innerHTML = "";
  for (const j of jobs) {
    const pct = j.total ? Math.min(100, (100 * j.sent) / j.total) : 0;
    const li = document.createElement("li");
    li.className = "job " + j.state;
    li.innerHTML = `
      <div class="job-top"><span class="job-name"></span><span class="job-state"></span></div>
      <div class="bar"><i></i></div>`;
    li.querySelector(".job-name").textContent = j.name;
    li.querySelector(".job-state").textContent =
      j.state === "failed" ? `failed: ${j.error}` :
      j.state === "running" ? `sending ${Math.round(pct)} %` :
      j.state === "done" ? "sent" : j.state;
    li.querySelector(".bar > i").style.width = (j.state === "done" ? 100 : pct) + "%";
    list.appendChild(li);
  }
}

// ---------------------------------------------------------------- controls
let speedPending = false;
const sendSpeed = debounce(async (v) => {
  try { await api("/api/speed", { method: "POST", body: { speed: v } }); }
  catch (err) { toast(err.message, true); }
  speedPending = false;
  if (state.preview) {            // the time estimate depends on the speed
    state.preview.seconds *= state.preview.speed / v;
    state.preview.speed = v;
    showEstimate();
  }
}, 400);

async function control(action) {
  try {
    const res = await api("/api/control", { method: "POST", body: { action } });
    if (res.detail) toast(res.detail);
    poll();
  } catch (err) {
    toast(err.message, true);
  }
}

// ---------------------------------------------------------------- lighting
let ledPatch = {};

const sendLed = debounce(async () => {
  const patch = ledPatch;
  ledPatch = {};
  try {
    await api("/api/led", { method: "POST", body: patch });
  } catch (err) {
    toast(err.message, true);
  }
  poll();
}, 150);

function setLed(key, value) {
  if (!state.led) return;
  state.led[key] = value;
  ledPatch[key] = value;
  renderLed();
  sendLed();
}

function renderLed() {
  const s = state.led;
  document.querySelectorAll("[data-mode]").forEach((b) => {
    b.classList.toggle("on", b.dataset.mode === s.mode);
    b.setAttribute("aria-pressed", String(b.dataset.mode === s.mode));
  });
  document.querySelectorAll("[data-for]").forEach((el) =>
    (el.hidden = el.dataset.for !== s.mode));
  $("#led-brightness").hidden = s.mode === "off";

  document.querySelectorAll("[data-led]").forEach((el) => {
    if (el.type === "checkbox") el.checked = s[el.dataset.led];
    else el.value = s[el.dataset.led];
  });
  const units = { offset: "°", track_width: " LEDs", brightness: " %",
                  track_bg: " %", palette_speed: "" };
  document.querySelectorAll("[data-out]").forEach((el) =>
    (el.textContent = s[el.dataset.out] + units[el.dataset.out]));
}

function renderLedStatus(st) {
  if (!st.led) return;
  $("#led-driver").textContent = "LED strip: " + st.led.driver;
  const warning = $("#track-warning");
  let text = "";
  if (st.led.mode === "track" && !st.position) {
    text = st.position_supported === false
      ? "The Arduino firmware can't report the position. Upload the current sketch."
      : "Waiting for the ball position…";
  }
  warning.textContent = text;
  warning.hidden = !text;
}

async function loadLed() {
  const data = await api("/api/led");
  const select = $("#palette");
  for (const p of data.palettes) select.add(new Option(p.label, p.id));
  state.led = data.settings;
  renderLed();

  document.querySelectorAll("[data-mode]").forEach((b) =>
    (b.onclick = () => setLed("mode", b.dataset.mode)));
  document.querySelectorAll("[data-led]").forEach((el) => {
    const isNumber = el.type === "range";
    el.oninput = () => setLed(el.dataset.led,
      el.type === "checkbox" ? el.checked : isNumber ? Number(el.value) : el.value);
  });
  document.querySelectorAll("[data-nudge]").forEach((b) =>
    (b.onclick = () => {
      const v = state.led.offset + Number(b.dataset.nudge);
      setLed("offset", Math.max(-180, Math.min(180, v)));
    }));
}

function init() {
  document.querySelectorAll("[data-action]").forEach((b) =>
    (b.onclick = () => control(b.dataset.action)));

  document.querySelectorAll("[data-tab]").forEach((b) =>
    (b.onclick = () => showTab(b.dataset.tab)));
  $("#btn-delete").onclick = deleteSelected;
  $("#btn-run").onclick = runSelected;
  $("#btn-preview").onclick = showPreview;
  $("#image-file").onchange = uploadImage;
  $("#btn-shuffle").onclick = () => { state.seed = randomSeed(); showPreview(); };
  $("#btn-smooth").onclick = () => control("reset_trail");
  $("#btn-shutdown").onclick = () => {
    if (confirm("Really shut the device down?")) control("shutdown");
  };

  $("#speed").oninput = (e) => {
    speedPending = true;
    $("#speed-out").textContent = `${e.target.value} %`;
    sendSpeed(Number(e.target.value));
  };

  window.addEventListener("resize", () => {
    drawTable();
    redrawThumbs();
  });

  loadLed().catch((err) => toast(err.message, true));

  loadPatterns().then(() => {
    if (state.patterns.length) selectPattern(state.patterns[0].id);
  }).catch((err) => toast(err.message, true));

  poll();
  setInterval(() => { if (!document.hidden) poll(); }, POLL_MS);
}

function redrawThumbs() {
  document.querySelectorAll(".tile").forEach((tile) => {
    const pts = state.thumbs[tile.dataset.id];
    if (pts && !tile.hidden) drawThumb(tile.querySelector("canvas"), pts);
  });
}

init();
