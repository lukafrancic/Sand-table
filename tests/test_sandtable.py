"""
Tests that need neither an Arduino nor a browser.  Run with:  pytest
"""
import sys
import time
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import stlib as st
from stlib import image
from stlib import drawings, leds, patterns, shapes
from stlib.config import load_config
from stlib.geometry import ANGLE_STEPS_RAD, RADIUS_STEPS_MM, moves_to_xy, thin_polyline


# ----------------------------------------------------------------- config
def test_config_defaults_and_override(tmp_path, monkeypatch):
    f = tmp_path / "c.toml"
    f.write_text('mode = "simulator"\n[serial]\nport = "COM3"\n')
    monkeypatch.delenv("SANDTABLE_MODE", raising=False)
    monkeypatch.delenv("SANDTABLE_COM", raising=False)
    cfg = load_config(f)
    assert cfg.mode == "simulator" and cfg.serial.port == "COM3"
    assert cfg.serial.baudrate == 115200          # untouched default

    monkeypatch.setenv("SANDTABLE_COM", "/dev/ttyACM0")
    assert load_config(f).serial.port == "/dev/ttyACM0"


def test_config_rejects_typos(tmp_path):
    f = tmp_path / "c.toml"
    f.write_text("[serial]\nprot = 'COM3'\n")
    with pytest.raises(ValueError):
        load_config(f)


def test_repo_config_is_valid(monkeypatch):
    monkeypatch.delenv("SANDTABLE_CONFIG", raising=False)
    load_config()


# --------------------------------------------------------------- patterns
def test_param_validation():
    sp = patterns.SpiralPattern()
    assert sp.parse({"r1": "100"})["r1"] == 100
    with pytest.raises(ValueError):
        sp.parse({"r1": 9999})
    with pytest.raises(ValueError):
        sp.parse({"bogus": 1})
    with pytest.raises(ValueError):
        sp.parse({"r1": "abc"})


BUILTIN = [p.id for p in patterns.all_patterns()
           if p.source == "parametric"]


def _xy(pm):
    moves = pm.moves()
    return moves_to_xy(moves, start_r_steps=moves[0, 0])


@pytest.mark.parametrize("pattern_id", BUILTIN)
def test_builtin_pattern_builds_inside_the_table(pattern_id):
    p = patterns.get_pattern(pattern_id)
    pm = p.build(p.parse({}), seed=3)
    xy = _xy(pm)
    assert np.hypot(xy[:, 0], xy[:, 1]).max() < 251
    assert len(list(pm)) == pm.total_moves


@pytest.mark.parametrize("pattern_id", BUILTIN)
@pytest.mark.parametrize("end", ["min", "max"])
def test_extreme_settings_work_or_explain(pattern_id, end):
    """Every slider at one end: a valid path or a readable ValueError."""
    p = patterns.get_pattern(pattern_id)
    for param in p.params:
        values = p.defaults()
        values[param.name] = getattr(param, end)
        try:
            pm = p.build(p.parse(values), seed=1)
        except ValueError as e:
            assert "must" in str(e) or "too" in str(e)
            continue
        assert pm.total_moves > 0


@pytest.mark.parametrize("pattern_id", ["maze", "perlin"])
def test_seed_is_reproducible(pattern_id):
    p = patterns.get_pattern(pattern_id)
    a, b, c = (p.build(p.parse({}), seed=n).moves() for n in (7, 7, 8))
    assert np.array_equal(a, b) and not np.array_equal(a, c)


@pytest.mark.parametrize("winding", [0, 0.5, 1])
def test_maze_is_one_loop_without_crossings(winding):
    width = 16
    path = shapes.maze_loop(width, 240, winding, np.random.default_rng(2))
    assert np.array_equal(path[0], path[-1])
    # only grid steps between grid points, and none visited twice, so the
    # line cannot cross or retrace itself
    assert np.allclose(np.abs(np.diff(path, axis=0)).sum(axis=1), width)
    assert len({tuple(p) for p in path[:-1]}) == len(path) - 1
    assert len(path) > 300
    assert np.hypot(*path[0]) < width       # starts next to the center


def test_sunflower_tour_visits_every_circle_once():
    pts = np.random.default_rng(0).uniform(-100, 100, (60, 2))
    order = shapes._short_tour(pts)
    assert order[0] == 0 and sorted(order) == list(range(60))


def test_densify_keeps_the_line():
    out = shapes.densify(np.array([[0, 0], [12, 0], [12, 3]]), max_seg=5)
    assert np.allclose(out, [[0, 0], [4, 0], [8, 0], [12, 0], [12, 3]])


def test_star_and_polygon_outlines_have_straight_edges():
    for outline, n in ((shapes.star(5, 0.4), 10), (shapes.polygon(4), 4)):
        corners = -2 * np.pi * np.arange(2) / n
        mid = corners.mean()
        ends = outline(corners)[:, None] * np.column_stack(
            (np.cos(corners), np.sin(corners)))
        point = outline(mid) * np.array([np.cos(mid), np.sin(mid)])
        u, v = ends[1] - ends[0], point - ends[0]
        assert abs(u[0] * v[1] - u[1] * v[0]) < 1e-9


@pytest.mark.parametrize("sides", [3, 4, 8])
def test_polygon_shapes(sides):
    p = patterns.PolygonPattern()
    pm = p.build(p.parse({"sides": sides, "count": 1,
                          "r_start": 100, "r_end": 100}))
    moves = pm.moves()
    xy = moves_to_xy(moves, start_r_steps=moves[0, 0])
    r = np.hypot(xy[:, 0], xy[:, 1])
    # edges stay straight: closest point to the center is the apothem
    apothem = 100 * np.cos(np.pi / sides)
    assert abs(r.min() - apothem) < 0.5 and abs(r.max() - 100) < 0.5
    # exactly one full clockwise turn, without rounding drift
    assert abs(moves[:, 1].sum() + 2 * np.pi * ANGLE_STEPS_RAD) <= 1


@pytest.mark.parametrize("sides", [0, 2, 9])
def test_polygon_rejects_other_shapes(sides):
    with pytest.raises(ValueError):
        patterns.PolygonPattern().parse({"sides": sides})


def test_circle_is_offset_from_the_center():
    p = patterns.CirclePattern()
    pm = p.build(p.parse({"offset": 75, "r_start": 150, "r_end": 150,
                          "count": 1}))
    moves = pm.moves()
    xy = moves_to_xy(moves, start_r_steps=moves[0, 0])
    r = np.hypot(xy[:, 0] - 75, xy[:, 1])
    assert abs(r.min() - 150) < 0.5 and abs(r.max() - 150) < 0.5


def test_circle_must_stay_on_the_table():
    p = patterns.CirclePattern()
    with pytest.raises(ValueError):
        p.build(p.parse({"offset": 150, "r_end": 150}))
    # through the table center is allowed
    p.build(p.parse({"offset": 100, "r_start": 100, "r_end": 100}))


def test_thinning_keeps_corners():
    line = np.linspace(0, 10, 101)
    xy = np.vstack((np.column_stack((line, 0 * line)),
                    np.column_stack((0 * line[1:] + 10, line[1:]))))
    out = thin_polyline(xy, min_dist=3)
    assert len(out) < 12
    assert any(np.allclose(p, (10, 0)) for p in out)
    assert np.allclose(out[0], xy[0]) and np.allclose(out[-1], xy[-1])


def test_moves_matches_iteration():
    pm = st.SpiralAboutCenter(0, 100, 3)
    assert np.array_equal(pm.moves(), np.array(list(st.SpiralAboutCenter(0, 100, 3))))
    pm = patterns.RosePattern().build({"petals": 3, "radius": 100,
                                       "rotations": 3, "rotate": 10})
    assert np.array_equal(pm.moves(), np.array(list(pm)))


def test_svg_patterns_load():
    patterns.load_svg_patterns(ROOT / "web" / "static" / "images")
    ids = {p.id for p in patterns.all_patterns()}
    assert {"infinity", "sovica", "zajcek"} <= ids
    p = patterns.get_pattern("sovica")
    assert p.build(p.parse({"count": 2})).total_moves > 0


# -------------------------------------------------------------- simulator
def test_simulator_draws_the_commanded_spiral():
    com = st.SimulatedCOM(time_scale=200)
    w = st.Worker(com)
    w.start_worker()
    try:
        w.start()
        w.add_PathMaker(st.SpiralAboutCenter(0, 100, 5), "spiral")
        deadline = time.time() + 10
        while time.time() < deadline:
            s = w.status()
            if s["jobs"][0]["state"] == "done" and not s["position"] is None \
                    and s["queue_depth"] == 0 and not s["moving"]:
                break
            time.sleep(0.05)
        pos = com.snapshot()["position"]
        assert abs(pos["r_mm"] - 100) < 1
        trail = com.trail_since(0)["points"]
        assert len(trail) > 50
        assert max(np.hypot(x, y) for x, y in trail) < 101
    finally:
        w.end_workers()


def test_clear_cancels_running_job():
    com = st.SimulatedCOM(time_scale=1)  # slow, so the job is still going
    w = st.Worker(com)
    w.start_worker()
    try:
        w.start()
        maze = patterns.get_pattern("maze")
        w.add_PathMaker(maze.build(maze.defaults(), seed=1), "maze")
        time.sleep(0.3)
        assert w.status()["busy"]
        w.stop(clear=True)
        time.sleep(0.5)
        s = w.status()
        assert not s["busy"] and s["jobs"][0]["state"] == "cancelled"
        assert s["queue_depth"] == 0
    finally:
        w.end_workers()


def test_speed_validation():
    com = st.SimulatedCOM()
    with pytest.raises(ValueError):
        com.update_speed(0)
    with pytest.raises(ValueError):
        com.update_speed(101)
    com.update_speed(50)
    assert com.snapshot()["speed"] == 50


# -------------------------------------------------------------------- API
# ------------------------------------------------------------------- LEDs
class _Ball:
    """Stands in for the motion controller."""
    def __init__(self, phi_deg=None):
        self.phi_deg = phi_deg
        self.tracking = None

    def snapshot(self):
        if self.phi_deg is None:
            return {"position": None}
        return {"position": {"phi_deg": self.phi_deg}}

    def set_position_tracking(self, enabled):
        self.tracking = enabled


def _controller(tmp_path, ball):
    cfg = load_config(ROOT / "config.toml").leds
    return leds.LedController(leds.NullStrip(), ball, cfg, tmp_path / "led.json")


def test_ws2812_encoding():
    data = leds.encode_ws2812(np.array([[255, 0, 128]], dtype=np.uint8), "GRB")
    body = data[1:1 + 9]
    bits = bin(int.from_bytes(body, "big"))[2:].zfill(72)
    triples = [bits[i:i + 3] for i in range(0, 72, 3)]
    value = int("".join("1" if t == "110" else "0" for t in triples), 2)
    assert set(triples) <= {"100", "110"}
    assert value == 0x00FF80          # green, red, blue


def test_tracking_light_follows_ball_and_offset(tmp_path):
    ball = _Ball(90)
    led = _controller(tmp_path, ball)
    led.update({"mode": "track", "offset": 0, "track_bg": 0})
    assert ball.tracking is True
    brightest = lambda: int(led.render(0).sum(axis=1).argmax())
    assert abs(brightest() - 273 / 4) <= 1
    led.update({"offset": 90})
    assert abs(brightest() - 273 / 2) <= 1
    led.update({"reverse": True})
    assert min(brightest(), 273 - brightest()) <= 1
    frame = led.render(0)
    assert (frame.sum(axis=1) > 0).sum() <= 31   # the rest stays dark
    led.update({"mode": "palette"})
    assert ball.tracking is False


def test_led_settings_are_saved_and_validated(tmp_path):
    led = _controller(tmp_path, _Ball())
    led.update({"mode": "color", "color": "#ff0000"})
    assert np.allclose(led.render(0)[5], [1, 0, 0])
    for bad in ({"mode": "disco"}, {"color": "red"}, {"offset": 999},
                {"nope": 1}, {"brightness": 10, "palette": "x"}):
        with pytest.raises(ValueError):
            led.update(bad)
    assert led.settings["brightness"] == 60      # nothing half applied
    assert _controller(tmp_path, _Ball()).settings["color"] == "#ff0000"


@pytest.mark.parametrize("name", ["desert", "oasis", "auto", "lava", "ocean",
                                  "rainbow"])
def test_palettes_render(tmp_path, name):
    led = _controller(tmp_path, _Ball())
    led.update({"mode": "palette", "palette": name})
    frame = led.render(1.0)
    assert frame.shape == (273, 3) and 0 <= frame.min() and frame.max() <= 1


# ------------------------------------------------- position over serial
def _fake_serial(monkeypatch, reply: bytes):
    import serial

    class Fake:
        def __init__(self, *a, **k):
            self.sent, self.buf, self.in_waiting = [], b"", 0

        def flush(self):
            pass

        def reset_input_buffer(self):
            self.buf = b""

        def write(self, data):
            self.sent.append(data)
            self.buf += reply

        def read_until(self, expected, size):
            return self.read(size)

        def read(self, n):
            out, self.buf = self.buf[:n], self.buf[n:]
            return out

    monkeypatch.setattr(serial, "Serial", Fake)
    monkeypatch.setattr(time, "sleep", lambda s: None)
    return st.SerialCOM("FAKE")


def test_position_is_polled_at_most_twice_a_second(monkeypatch):
    r, phi = int(100 * RADIUS_STEPS_MM), -int(2 * np.pi * ANGLE_STEPS_RAD) // 4
    reply = (b"ab\x75" + r.to_bytes(4, "big", signed=True)
             + phi.to_bytes(4, "big", signed=True))
    com = _fake_serial(monkeypatch, reply)
    com._poll_position()
    assert com._serial.sent == []                 # not asked for yet
    com.set_position_tracking(True)
    now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    for _ in range(40):                           # 2 s of the 50 ms loop
        com._poll_position()
        now[0] += 0.05
    assert len(com._serial.sent) == 4
    pos = com.snapshot()["position"]
    assert pos["r_mm"] == pytest.approx(100, abs=0.1)
    assert pos["phi_deg"] == pytest.approx(270, abs=0.1)


def test_old_firmware_is_not_polled_again(monkeypatch):
    com = _fake_serial(monkeypatch, b"ab\x70")
    com.set_position_tracking(True)
    com._poll_position()
    com._next_pos_request = 0
    com._poll_position()
    assert len(com._serial.sent) == 1
    assert com.snapshot()["position_supported"] is False
    assert com.snapshot()["position"] is None


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("SANDTABLE_MODE", "simulator")
    cfg = tmp_path / "config.toml"          # keep the real LED settings safe
    cfg.write_text('[leds]\ndriver = "sim"\nsettings_file = %r\n'
                   '[server]\ndrawings_dir = %r\n'
                   % (str(tmp_path / "led.json"), str(tmp_path / "drawings")))
    monkeypatch.setenv("SANDTABLE_CONFIG", str(cfg))
    sys.path.insert(0, str(ROOT / "web"))
    import main
    with TestClient(main.app) as c:
        yield c


def test_api_flow(client):
    pats = client.get("/api/patterns").json()
    ids = [p["id"] for p in pats]
    assert "spiral" in ids and "circle" in ids

    st_ = client.get("/api/status?trail_since=0").json()
    assert st_["simulated"] is True and "trail" in st_

    pv = client.post("/api/patterns/spiral/preview",
                     json={"params": {"rotations": 3}}).json()
    assert len(pv["points"]) > 10 and pv["seconds"] > 0

    r = client.post("/api/patterns/spiral/run", json={"params": {"r1": 120}})
    assert r.status_code == 200 and r.json()["total"] == 2

    assert client.post("/api/patterns/spiral/run",
                       json={"params": {"r1": 9999}}).status_code == 422
    assert client.post("/api/patterns/nope/run", json={}).status_code == 404
    assert client.post("/api/speed", json={"speed": 40}).json()["speed"] == 40
    assert client.post("/api/speed", json={"speed": 0}).status_code == 422
    for a in ("home", "start", "stop", "clear", "reset_trail"):
        assert client.post("/api/control", json={"action": a}).status_code == 200
    assert client.post("/api/control", json={"action": "x"}).status_code == 400


def test_shutdown_is_inert_in_simulator(client):
    r = client.post("/api/control", json={"action": "shutdown"}).json()
    assert r["executed"] is False


def test_led_api(client):
    info = client.get("/api/led").json()
    assert info["count"] == 273 and info["palettes"]
    r = client.post("/api/led", json={"mode": "track", "offset": 12})
    assert r.status_code == 200 and r.json()["offset"] == 12
    assert client.post("/api/led", json={"offset": 500}).status_code == 422
    status = client.get("/api/status").json()
    assert status["led"]["mode"] == "track"
    assert len(status["led"]["frame"]) == 273 * 6


def test_drawing_is_saved_loaded_and_deleted(client, tmp_path):
    pts = [[0, 100], [50, 100], [50, 20]]
    r = client.post("/api/drawings", json={"name": "<My> & shape", "points": pts})
    assert r.status_code == 200
    made = r.json()
    assert made["deletable"] and made["source"] == "image"
    assert len(list((tmp_path / "drawings").glob("*.svg"))) == 1

    drawings.load(tmp_path / "drawings")                  # as after a restart
    p = patterns.get_pattern(made["id"])
    assert p.label == "<My> & shape"
    pm = p.build(p.parse({}))
    # upright after homing: the first point is at 90 degrees
    assert pm.moves()[0, 1] == round(np.pi / 2 * ANGLE_STEPS_RAD)
    assert pm.moves()[0, 0] == pytest.approx(100 * RADIUS_STEPS_MM, abs=1)

    assert client.delete("/api/drawings/" + made["id"]).status_code == 200
    assert not list((tmp_path / "drawings").glob("*.svg"))
    assert client.delete("/api/drawings/" + made["id"]).status_code == 404


def test_drawing_files_are_named_after_the_drawing(tmp_path):
    pts = [[0, 10], [20, 30]]
    made = [drawings.save(tmp_path, n, pts)
            for n in ("Zajček 2!", "Zajček 2!", "★")]
    assert [m.svg_file.name for m in made] == [
        "user_zajcek_2.svg", "user_zajcek_2_2.svg", "user_drawing.svg"]
    for m in made:
        patterns.unregister(m.id)


def test_svg_drawings_can_be_scaled():
    patterns.load_svg_patterns(ROOT / "web" / "static" / "images")
    p = patterns.get_pattern("sovica")
    reach = lambda size: p.build(p.parse(
        {"first": size, "last": size})).moves()[:, 0].max()
    assert reach(50) == pytest.approx(reach(100) / 2, rel=0.02)


def test_shipped_patterns_cannot_be_deleted(client):
    for pattern_id in ("sovica", "spiral"):
        assert client.delete("/api/drawings/" + pattern_id).status_code == 403
    assert (ROOT / "web/static/images/sovica/source.svg").exists()


@pytest.mark.parametrize("points", [[], [[0, 0]], [[0, 0], [999, 0]],
                                    [[0, 0], ["a", 1]], [[0, 0, 0], [1, 1, 1]]])
def test_bad_drawings_are_rejected(client, points):
    r = client.post("/api/drawings", json={"name": "x", "points": points})
    assert r.status_code == 422


def test_index_served(client):
    assert "Sand table" in client.get("/").text


def test_image_wiggles_only_where_dark(tmp_path):
    img = np.full((100, 100), 255, np.uint8)
    img[:, :50] = 0                                  # left half black
    f = tmp_path / "half.png"
    Image.fromarray(img).save(f)
    p = patterns.ImagePattern(f)
    dark = p.darkness(p.parse({"smoothing": 0}))
    assert dark[120, 40] > 0.9 and dark[120, 200] < 0.1

    xy = image.wiggle_spiral(dark, 200, 10, 9, 9)
    r = np.hypot(xy[:, 0], xy[:, 1])
    angle = np.unwrap(np.arctan2(xy[:, 1], xy[:, 0]))
    off = np.abs(r - np.minimum(10 * angle / (2 * np.pi), 200))
    assert off[xy[:, 0] > 20].max() < 0.5 and off[xy[:, 0] < -20].max() > 3


def test_bad_upload_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        image.store_upload(b"not a picture", tmp_path / "x.png")


def test_lines_are_closer_where_dark():
    dark = np.zeros((240, 240))
    dark[:, :120] = 1                                # left half black
    xy = image.spaced_spiral(dark, 200, 8, 24)
    # radii where the line crosses the two horizontal half axes
    y = xy[:, 1]
    cross = np.where(np.diff(np.signbit(y)))[0]
    x = xy[cross, 0]
    left = np.sum((x < -20) & (x > -190))
    right = np.sum((x > 20) & (x < 190))
    assert left > 2.5 * right
    assert np.hypot(*xy.T).max() <= 200.001


def test_adaptive_fill_is_denser_where_dark_and_upright():
    dark = np.zeros((240, 240))
    dark[:, :120] = 1                                # left half black
    xy = image.adaptive_fill(dark, 200, 4, 24)
    assert np.sum(xy[:, 0] < -10) > 8 * np.sum(xy[:, 0] > 10)
    assert np.hypot(*xy.T).max() <= 200
    assert np.allclose(xy[0], 0)     # starting in the center fixes the angle

    p = patterns.ImagePattern()
    pm = p.build(p.parse({"style": 2}))
    moves = pm.moves()
    end = moves[:, 1].sum() / ANGLE_STEPS_RAD
    assert moves[0, 1] == 0 and abs(end) < 2 * np.pi * 50


def test_hatching_fills_dark_regions_and_leaves_light_flat():
    dark = np.zeros((240, 240))
    dark[60:180, 30:100] = 1                         # black box on the left
    xy = image.hatch(dark, 200, 5, 10, 40)
    assert np.allclose(xy[0], 0)
    assert np.hypot(*xy.T).max() <= 200
    assert xy[:, 0].max() < 5                        # nothing right of center
    assert len(xy) > 20

    blank = image.hatch(np.zeros((240, 240)), 200, 5, 10, 40)
    assert np.allclose(blank, 0)

    p = patterns.ImagePattern()
    assert len(p.build(p.parse({"style": 3})).moves()) > 10


def test_dark_patch_does_not_move_the_lines_outside():
    dark = np.zeros((240, 240))
    dark[100:140, 150:190] = 1                       # small patch, right side
    plain = image.spaced_spiral(np.zeros((240, 240)), 200, 8, 24)
    patched = image.spaced_spiral(dark, 200, 8, 24)
    assert len(patched) > len(plain)
    far = lambda xy: xy[xy[:, 0] < -5]               # the side without patch
    assert np.allclose(far(plain), far(patched))

