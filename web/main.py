"""
Sand table web server.

Run with ``python run.py`` from the repository root (or, as before,
``uvicorn main:app`` from this folder). Which controller is used - real
Arduino or simulator - comes from config.toml, see ``stlib/config.py``.
"""
import io
import logging
import shlex
import socket
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from PIL import Image

import stlib as st
from stlib import drawings, leds, patterns
from stlib import image
from stlib.geometry import moves_to_xy, thin_polyline

STATIC = Path(__file__).resolve().parent / "static"
THUMBNAIL_POINTS = 700
IMAGE_FILE = ROOT / "user_photos" / "photo.png"
MAX_UPLOAD = 15 * 1024 * 1024
log = logging.getLogger("sandtable")


def get_ip() -> str | None:
    """The address other devices on the network can reach this one at."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # no packet is actually sent
            return s.getsockname()[0]
    except OSError:
        return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = st.load_config()
    patterns.load_svg_patterns(STATIC / "images")
    drawings.load(ROOT / cfg.server.drawings_dir)

    com = st.create_com(cfg)
    worker = st.Worker(com)
    worker.start_worker()
    worker.start()
    worker.home()

    led = leds.LedController(leds.create_strip(cfg.leds), com, cfg.leds,
                             ROOT / cfg.leds.settings_file)
    led.start()

    patterns.get_pattern("photo").image_file = IMAGE_FILE
    app.state.cfg = cfg
    app.state.led = led
    app.state.worker = worker
    app.state.preview_cache = {}
    log.info("Sand table ready: %s", com.info())
    try:
        yield
    finally:
        led.stop()
        worker.stop(clear=True)
        worker.end_workers()
        close = getattr(com, "close", None)
        if close:
            close()


app = FastAPI(title="Sand table", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
class PatternRequest(BaseModel):
    params: dict = Field(default_factory=dict)
    seed: int | None = None


class DrawingRequest(BaseModel):
    name: str
    points: list


class ControlRequest(BaseModel):
    action: str


class SpeedRequest(BaseModel):
    speed: int = Field(ge=1, le=100)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _worker() -> st.Worker:
    return app.state.worker


def _pattern(pattern_id: str) -> patterns.Pattern:
    try:
        return patterns.get_pattern(pattern_id)
    except KeyError as e:
        raise HTTPException(404, str(e.args[0]))


def _build(pattern: patterns.Pattern, req: PatternRequest) -> st.PathMaker:
    """Validate the request and create the PathMaker, mapping errors to 422."""
    try:
        values = pattern.parse(req.params)
        return pattern.build(values, seed=req.seed)
    except (ValueError, TypeError) as e:
        raise HTTPException(422, str(e))


def _preview(pattern: patterns.Pattern, req: PatternRequest,
             max_points: int | None = None) -> dict:
    pm = _build(pattern, req)
    moves = pm.moves()
    xy = moves_to_xy(moves, max_points=max_points)
    if max_points is None:
        xy = thin_polyline(xy)
    return {
        "points": [[round(x, 1), round(y, 1)] for x, y in xy],
        "moves": int(len(moves)),
        "seconds": _worker().estimate_seconds(pm),
        "speed": _worker().com.snapshot()["speed"],
    }


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------
@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(STATIC / "index.html")


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
@app.get("/api/status")
def status(request: Request, trail_since: int | None = None,
           trail_epoch: int | None = None):
    """
    Table status. In simulator mode, passing ``trail_since`` (the number of
    trail points the page already holds) also returns the newly drawn points.
    """
    data = _worker().status()
    com = _worker().com
    data["device"] = {"info": com.info(), "ip": get_ip(),
                      "port": request.url.port or 80}
    data["led"] = app.state.led.status()
    if trail_since is not None and hasattr(com, "trail_since"):
        data["trail"] = com.trail_since(trail_since, trail_epoch)
    return data


@app.get("/api/led")
def get_led():
    led = app.state.led
    return {
        "settings": led.settings,
        "palettes": [{"id": k, "label": v[0]} for k, v in leds.PALETTES.items()],
        "count": led.count,
    }


@app.post("/api/led")
def set_led(changes: dict):
    """Change some of the LED settings."""
    try:
        return app.state.led.update(changes)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get("/api/patterns")
def list_patterns():
    return [p.to_dict() for p in patterns.all_patterns()]


@app.put("/api/image")
async def upload_image(request: Request):
    """Replace the picture of the photo pattern (raw file as the body)."""
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, "The image is larger than 15 MB")
    try:
        image.store_upload(data, IMAGE_FILE)
    except ValueError as e:
        raise HTTPException(422, str(e))
    app.state.preview_cache.pop("photo", None)
    return {"ok": True}


@app.post("/api/image/processed")
def processed_image(req: PatternRequest):
    """The smoothed picture, to help with tuning the settings."""
    pattern = _pattern("photo")
    try:
        values = pattern.parse(req.params)
        dark = pattern.darkness(values)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if values["style"] == 3:                  # show the brightness regions
        count = int(values["levels"])
        dark = image.regions(dark, count) / (count - 1)
    buf = io.BytesIO()
    Image.fromarray((255 * (1 - dark)).astype("uint8")).save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png")


@app.post("/api/drawings")
def save_drawing(req: DrawingRequest):
    try:
        pattern = drawings.save(ROOT / app.state.cfg.server.drawings_dir,
                                req.name, req.points)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return pattern.to_dict()


@app.delete("/api/drawings/{pattern_id}")
def delete_drawing(pattern_id: str):
    _pattern(pattern_id)  # 404 if unknown
    try:
        drawings.delete(pattern_id)
    except PermissionError as e:
        raise HTTPException(403, str(e))
    app.state.preview_cache.pop(pattern_id, None)
    return {"ok": True}


@app.get("/api/patterns/{pattern_id}/preview")
def preview_defaults(pattern_id: str):
    """Preview with default parameters (cached, used for the thumbnails)."""
    cache = app.state.preview_cache
    if pattern_id not in cache:
        cache[pattern_id] = _preview(_pattern(pattern_id),
                                     PatternRequest(seed=1),
                                     max_points=THUMBNAIL_POINTS)
    return cache[pattern_id]


@app.post("/api/patterns/{pattern_id}/preview")
def preview(pattern_id: str, req: PatternRequest):
    return _preview(_pattern(pattern_id), req)


@app.post("/api/patterns/{pattern_id}/run")
def run_pattern(pattern_id: str, req: PatternRequest):
    pattern = _pattern(pattern_id)
    pm = _build(pattern, req)
    job = _worker().add_PathMaker(pm, name=pattern.label)
    return job.to_dict()


@app.post("/api/control")
def control(req: ControlRequest):
    worker = _worker()
    match req.action:
        case "home":
            worker.home()
        case "start":
            worker.start()
        case "stop":
            worker.stop()
        case "clear":
            worker.stop(clear=True)
        case "reset_trail":
            if not hasattr(worker.com, "reset_trail"):
                raise HTTPException(400, "Only available in simulator mode")
            worker.com.reset_trail()
        case "shutdown":
            return _shutdown()
        case _:
            raise HTTPException(400, f"Unknown action '{req.action}'")
    return {"ok": True}


@app.post("/api/speed")
def set_speed(req: SpeedRequest):
    _worker().update_speed(req.speed)
    return {"ok": True, "speed": req.speed}


def _shutdown() -> dict:
    worker = _worker()
    worker.stop(clear=True)
    if worker.com.SIMULATED:
        return {"ok": True, "executed": False,
                "detail": "Simulator mode: the device was not shut down."}

    cmd = app.state.cfg.server.shutdown_command

    def run():
        # give the HTTP response time to get out first
        threading.Event().wait(1.0)
        try:
            subprocess.run(shlex.split(cmd), check=True)
        except Exception:
            log.exception("Failed to shutdown device")

    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "executed": True, "detail": "Shutting down..."}
