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

  // selected pattern preview
  if (state.preview) {
    ctx.strokeStyle = "#6cc4b4";
    ctx.lineWidth = 1.5;
    ctx.setLineDash([5, 4]);
    strokePath(ctx, state.preview.points, toPx);
    ctx.setLineDash([]);
  }

  // what the simulator has drawn
  if (state.trail.length) {
    ctx.strokeStyle = "#e3b866";
    ctx.lineWidth = 2;
    strokePath(ctx, state.trail, toPx);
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
    tile.innerHTML = `<canvas></canvas><span></span>`;
    tile.querySelector("span").textContent = p.label;
    tile.onclick = () => selectPattern(p.id);
    gallery.appendChild(tile);

    // thumbnails are drawn from the real path, loaded in the background
    api(`/api/patterns/${p.id}/preview`)
      .then((pv) => {
        state.thumbs[p.id] = pv.points;
        drawThumb(tile.querySelector("canvas"), pv.points);
      })
      .catch(() => {});
  }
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
  buildParams(p);
  refreshPreview();
}

function randomSeed() {
  return 1 + Math.floor(Math.random() * 2 ** 31);
}

function buildParams(p) {
  const box = $("#params");
  box.innerHTML = "";
  for (const q of p.params) {
    const row = document.createElement("div");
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
      refreshPreview();
    };
    rng.oninput = () => set(Number(rng.value));
    num.oninput = () => { if (num.value !== "") set(Number(num.value)); };
    box.appendChild(row);
  }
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
    refreshPreview();
  };
  return row;
}

let previewCounter = 0;
const refreshPreview = debounce(async () => {
  const p = state.selected;
  if (!p) return;
  const mine = ++previewCounter;
  try {
    const pv = await api(`/api/patterns/${p.id}/preview`, {
      method: "POST",
      body: { params: state.values, seed: state.seed },
    });
    if (mine !== previewCounter) return;  // a newer request is on its way
    state.preview = pv;
    $("#estimate").textContent =
      `≈ ${formatDuration(pv.seconds)} at ${pv.speed} % speed`;
    $("#btn-run").disabled = false;
  } catch (err) {
    if (mine !== previewCounter) return;
    state.preview = null;
    $("#estimate").textContent = err.message;
    $("#btn-run").disabled = true;
  }
  drawTable();
}, 150);

async function runSelected() {
  const p = state.selected;
  if (!p) return;
  try {
    await api(`/api/patterns/${p.id}/run`, {
      method: "POST",
      body: { params: state.values, seed: state.seed },
    });
    toast(`${p.label} added to the queue`);
    if (p.randomized) state.seed = randomSeed();  // next one is a new drawing
    if (p.randomized) refreshPreview();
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
  refreshPreview();   // the time estimate depends on the speed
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

  $("#btn-run").onclick = runSelected;
  $("#btn-shuffle").onclick = () => { state.seed = randomSeed(); refreshPreview(); };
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
    if (pts) drawThumb(tile.querySelector("canvas"), pts);
  });
}

init();
