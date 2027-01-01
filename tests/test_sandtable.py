"""
Tests that need neither an Arduino nor a browser.  Run with:  pytest
"""
import sys
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import stlib as st
from stlib import leds, patterns
from stlib.config import load_config
from stlib.geometry import ANGLE_STEPS_RAD, RADIUS_STEPS_MM, moves_to_xy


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


def test_all_builtin_patterns_build_inside_the_table():
    for p in [patterns.SpiralPattern(), patterns.PolygonPattern(),
              patterns.RosePattern(),
              patterns.RandomLinesPattern()]:
        pm = p.build(p.parse({}), seed=3)
        xy = moves_to_xy(pm.moves())
        assert np.hypot(xy[:, 0], xy[:, 1]).max() < 252, p.id
        assert len(list(pm)) == pm.total_moves


@pytest.mark.parametrize("sides", [0, 3, 4, 12])
def test_polygon_shapes(sides):
    p = patterns.PolygonPattern()
    pm = p.build(p.parse({"sides": sides, "count": 1,
                          "r_start": 100, "r_end": 100}))
    moves = pm.moves()
    xy = moves_to_xy(moves, start_r_steps=moves[0, 0])
    r = np.hypot(xy[:, 0], xy[:, 1])
    # edges stay straight: closest point to the center is the apothem
    apothem = 100 * np.cos(np.pi / sides) if sides else 100
    assert abs(r.min() - apothem) < 0.5 and abs(r.max() - 100) < 0.5
    # exactly one full clockwise turn, without rounding drift
    assert abs(moves[:, 1].sum() + 2 * np.pi * ANGLE_STEPS_RAD) <= 1


def test_polygon_rejects_two_sides():
    with pytest.raises(ValueError):
        patterns.PolygonPattern().parse({"sides": 2})


def test_random_lines_seed_is_reproducible():
    a = st.RandomLines(15, seed=7).moves()
    b = st.RandomLines(15, seed=7).moves()
    c = st.RandomLines(15, seed=8).moves()
    assert np.array_equal(a, b) and not np.array_equal(a, c)


def test_moves_matches_iteration():
    pm = st.SpiralAboutCenter(0, 100, 3)
    assert np.array_equal(pm.moves(), np.array(list(st.SpiralAboutCenter(0, 100, 3))))
    pm = patterns.RosePattern().build({"petals": 3, "radius": 100,
                                       "rotations": 3, "rotate": 10})
    assert np.array_equal(pm.moves(), np.array(list(pm)))


def test_svg_patterns_load():
    patterns.load_svg_patterns(ROOT / "web" / "static" / "images")
    ids = {p.id for p in patterns.all_patterns()}
    assert {"blade", "infinity", "krog"} <= ids
    p = patterns.get_pattern("krog")
    assert p.build(p.parse({"rotations": 2})).total_moves > 0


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
        w.add_PathMaker(st.RandomLines(100, seed=1), "lines")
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
    r, phi = int(100 * RADIUS_STEPS_MM), -26500 // 4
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
                   % str(tmp_path / "led.json"))
    monkeypatch.setenv("SANDTABLE_CONFIG", str(cfg))
    sys.path.insert(0, str(ROOT / "web"))
    import main
    with TestClient(main.app) as c:
        yield c


def test_api_flow(client):
    pats = client.get("/api/patterns").json()
    ids = [p["id"] for p in pats]
    assert "spiral" in ids and "krog" in ids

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


def test_index_served(client):
    assert "Sand table" in client.get("/").text
