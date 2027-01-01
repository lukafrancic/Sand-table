"use strict";
// Drawing pad: strokes are smoothed, repeated around the center and saved as
// one continuous line. Coordinates are in mm, y upwards.

const DRAW_R = 245;
let strokes = [];
let stroke = null;

function resample(pts, gap) {
  const out = [pts[0]];
  let [x, y] = pts[0];
  for (const [nx, ny] of pts.slice(1)) {
    let d = Math.hypot(nx - x, ny - y);
    while (d >= gap) {
      x += ((nx - x) * gap) / d;
      y += ((ny - y) * gap) / d;
      out.push([x, y]);
      d -= gap;
    }
  }
  out.push(pts[pts.length - 1]);
  return out;
}

/** Moving average, the window shrinks at the ends so they stay put. */
function smooth(pts, half) {
  return pts.map((_, i) => {
    const h = Math.min(half, i, pts.length - 1 - i);
    let x = 0, y = 0;
    for (let j = i - h; j <= i + h; j++) { x += pts[j][0]; y += pts[j][1]; }
    return [x / (2 * h + 1), y / (2 * h + 1)];
  });
}

/** The finished line: smoothed strokes joined, mirrored and rotated. */
function drawnLine() {
  const all = strokes.concat(stroke ? [stroke] : []);
  const half = Number($("#draw-smooth").value);
  let base = all.flatMap((s) => smooth(resample(s, 3), half));
  if (!base.length) return [];
  if ($("#draw-mirror").checked) {
    // mirrored on the line through the first point, drawn backwards so it
    // joins up with the end of the original
    const a = 2 * Math.atan2(base[0][1], base[0][0]);
    base = base.concat(base.slice().reverse().map(([x, y]) =>
      [x * Math.cos(a) + y * Math.sin(a), x * Math.sin(a) - y * Math.cos(a)]));
  }
  const n = Number($("#draw-sym").value);
  const out = [];
  for (let k = 0; k < n; k++) {
    const a = (2 * Math.PI * k) / n;
    for (const [x, y] of base) {
      out.push([x * Math.cos(a) - y * Math.sin(a), x * Math.sin(a) + y * Math.cos(a)]);
    }
  }
  return out;
}

function drawPad() {
  $("#smooth-out").textContent = $("#draw-smooth").value;
  $("#sym-out").textContent = $("#draw-sym").value + " ×";
  const canvas = $("#pad");
  const ctx = fitCanvas(canvas);
  const size = canvas.clientWidth, c = size / 2, scale = (c - 4) / 251;
  ctx.clearRect(0, 0, size, size);
  ctx.fillStyle = "#2a2318";
  ctx.beginPath();
  ctx.arc(c, c, 251 * scale, 0, 2 * Math.PI);
  ctx.fill();
  const line = drawnLine();
  ctx.strokeStyle = "#e3b866";
  ctx.lineWidth = 2;
  ctx.lineJoin = ctx.lineCap = "round";
  strokePath(ctx, line, (x, y) => [c + x * scale, c - y * scale]);
}

function padPoint(e) {
  const box = $("#pad").getBoundingClientRect();
  const c = box.width / 2, scale = (c - 4) / 251;
  let x = (e.clientX - box.left - c) / scale;
  let y = (c - (e.clientY - box.top)) / scale;
  const r = Math.hypot(x, y);
  if (r > DRAW_R) { x *= DRAW_R / r; y *= DRAW_R / r; }
  return [x, y];
}

async function saveDrawing() {
  let line = drawnLine();
  const name = $("#draw-name").value.trim();
  if (line.length < 2 || !name) {
    $("#draw-error").textContent = line.length < 2 ? "Draw something first." : "Give it a name.";
    return;
  }
  // stay below the server's point limit
  for (let gap = 3; line.length > 5000; gap += 1) line = resample(line, gap);
  $("#btn-save").disabled = true;
  try {
    const made = await api("/api/drawings", { method: "POST", body: { name, points: line } });
    strokes = [];
    $("#draw-name").value = "";
    $("#draw-dialog").close();
    await loadPatterns();
    selectPattern(made.id);
    toast(`Saved "${made.label}"`);
  } catch (err) {
    $("#draw-error").textContent = err.message;
  }
  $("#btn-save").disabled = false;
}

(function initPad() {
  const pad = $("#pad");
  $("#btn-new").onclick = () => {
    $("#draw-error").textContent = "";
    $("#draw-dialog").showModal();
    drawPad();
  };
  pad.onpointerdown = (e) => {
    pad.setPointerCapture(e.pointerId);
    stroke = [padPoint(e)];
  };
  pad.onpointermove = (e) => {
    if (!stroke) return;
    stroke.push(padPoint(e));
    drawPad();
  };
  pad.onpointerup = pad.onpointercancel = () => {
    if (stroke && stroke.length > 1) strokes.push(stroke);
    stroke = null;
    drawPad();
  };
  $("#btn-undo").onclick = () => { strokes.pop(); drawPad(); };
  $("#btn-wipe").onclick = () => { strokes = []; drawPad(); };
  $("#btn-cancel").onclick = () => $("#draw-dialog").close();
  $("#btn-save").onclick = saveDrawing;
  for (const id of ["#draw-smooth", "#draw-sym", "#draw-mirror"]) $(id).oninput = drawPad;
})();
