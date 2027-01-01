"""
WS2812B LED ring driven directly from the Raspberry Pi.

The data line goes to GPIO10 (SPI0 MOSI). Using SPI needs no root rights and
the timing is done by hardware, so it is not disturbed by the web server.

:class:`LedController` renders the effects on its own thread.
"""
import json
import logging
import math
import re
import threading
import time
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Output drivers
# ---------------------------------------------------------------------------
# One WS2812 bit is sent as three SPI bits at 2.4 MHz: 0 -> 100, 1 -> 110
_BIT_LUT = np.zeros((256, 3), dtype=np.uint8)
for _value in range(256):
    _bits = 0
    for _i in range(7, -1, -1):
        _bits = (_bits << 3) | (0b110 if (_value >> _i) & 1 else 0b100)
    _BIT_LUT[_value] = list(_bits.to_bytes(3, "big"))

SPI_HZ = 2_400_000
_RESET = bytes(90)  # 300 us low latches the data


def encode_ws2812(rgb: np.ndarray, order: str = "GRB") -> bytes:
    """Turn an [N, 3] uint8 RGB array into the SPI byte stream."""
    channels = ["RGB".index(c) for c in order]
    data = _BIT_LUT[rgb[:, channels].reshape(-1)].reshape(-1)
    return _RESET[:1] + data.tobytes() + _RESET


class SpiStrip:
    name = "SPI (GPIO10)"

    def __init__(self, bus: int = 0, device: int = 0, order: str = "GRB"):
        import spidev  # only available on the Pi

        self._spi = spidev.SpiDev()
        self._spi.open(bus, device)
        self._spi.max_speed_hz = SPI_HZ
        self._spi.mode = 0
        self.order = order

    def show(self, rgb: np.ndarray) -> None:
        self._spi.writebytes2(encode_ws2812(rgb, self.order))

    def close(self) -> None:
        self._spi.close()


class NullStrip:
    """Used without hardware, the web page still shows the ring."""
    name = "simulated"

    def show(self, rgb: np.ndarray) -> None:
        pass

    def close(self) -> None:
        pass


def create_strip(cfg):
    """Create the output described by the ``[leds]`` config section."""
    if cfg.driver == "sim":
        return NullStrip()
    try:
        return SpiStrip(cfg.spi_bus, cfg.spi_device, cfg.color_order)
    except Exception as e:  # no spidev, SPI disabled, no permission ...
        if cfg.driver == "spi":
            raise
        log.warning("LED strip not available (%s) -> simulating it", e)
        return NullStrip()


# ---------------------------------------------------------------------------
# Palettes: (position 0..1, (r, g, b)). First and last colour match so that
# they wrap around the ring without a seam.
# ---------------------------------------------------------------------------
PALETTES = {
    "desert": ("Desert", [(0, (255, 84, 0)), (.25, (249, 160, 20)),
                          (.5, (198, 120, 26)), (.75, (249, 160, 20)),
                          (1, (255, 84, 0))]),
    "oasis": ("Oasis", [(0, (10, 193, 22)), (.25, (35, 185, 219)),
                        (.5, (35, 219, 177)), (.75, (35, 185, 219)),
                        (1, (10, 193, 22))]),
    "auto": ("Desert ↔ Oasis", None),
    "lava": ("Lava", [(0, (120, 0, 0)), (.3, (255, 40, 0)),
                      (.5, (255, 190, 30)), (.7, (255, 40, 0)),
                      (1, (120, 0, 0))]),
    "ocean": ("Ocean", [(0, (0, 20, 120)), (.35, (0, 120, 200)),
                        (.5, (120, 230, 220)), (.65, (0, 120, 200)),
                        (1, (0, 20, 120))]),
    "rainbow": ("Rainbow", [(0, (255, 0, 0)), (1 / 6, (255, 255, 0)),
                            (2 / 6, (0, 255, 0)), (3 / 6, (0, 255, 255)),
                            (4 / 6, (0, 0, 255)), (5 / 6, (255, 0, 255)),
                            (1, (255, 0, 0))]),
}
AUTO_PERIOD = 60.0  # s for desert -> oasis -> desert


def _sample(name: str, x: np.ndarray) -> np.ndarray:
    """Palette colours (0..1) at positions x (wrapping)."""
    stops = PALETTES[name][1]
    pos = [p for p, _ in stops]
    x = np.mod(x, 1.0)
    return np.column_stack(
        [np.interp(x, pos, [c[i] for _, c in stops]) for i in range(3)]) / 255


def _hex_rgb(value: str) -> np.ndarray:
    return np.array([int(value[i:i + 2], 16) for i in (1, 3, 5)]) / 255


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------
MODES = ("off", "color", "palette", "track")
DEFAULTS = {
    "mode": "palette",
    "brightness": 60,          # % of the configured max brightness
    "color": "#ffb060",
    "palette": "auto",
    "palette_speed": 10,       # -100..100, revolutions per 1000 s
    "track_color": "#ffffff",
    "track_bg_color": "#ff6a00",
    "track_bg": 4,             # % background brightness while tracking
    "track_width": 30,         # LEDs
    "offset": -50,             # deg, LEDuino used -38 of 273 LEDs
    "reverse": False,          # strip runs against the table's rotation
}
_RANGES = {"brightness": (0, 100), "palette_speed": (-100, 100),
           "track_bg": (0, 100), "track_width": (3, 136),
           "offset": (-180, 180)}


def validate_setting(key: str, value):
    """Check one setting, returns the converted value or raises ValueError."""
    if key not in DEFAULTS:
        raise ValueError(f"Unknown LED setting '{key}'")
    if key == "mode":
        if value not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
    elif key == "palette":
        if value not in PALETTES:
            raise ValueError(f"Unknown palette '{value}'")
    elif key.endswith("color"):
        if not isinstance(value, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
            raise ValueError(f"{key} must look like #rrggbb")
    elif key == "reverse":
        if not isinstance(value, bool):
            raise ValueError("reverse must be true or false")
    else:
        lo, hi = _RANGES[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or not lo <= value <= hi:
            raise ValueError(f"{key} must be between {lo} and {hi}")
        value = int(round(value))
    return value


# ---------------------------------------------------------------------------
# Controller
# ---------------------------------------------------------------------------
class LedController:
    """
    :param strip: SpiStrip or NullStrip
    :param com: motion controller, asked for the ball position in track mode
    :param cfg: the ``[leds]`` config section
    :param settings_file: where the page's settings are remembered
    """
    FPS = 30
    CORRECTION = np.array([255, 176, 240]) / 255  # FastLED TypicalLEDStrip

    def __init__(self, strip, com, cfg, settings_file: Path):
        self.strip = strip
        self.com = com
        self.count = cfg.count
        self.max_brightness = cfg.max_brightness
        self.settings_file = Path(settings_file)
        self.settings = self._load()

        self._angle = None       # smoothed ball angle shown on the ring
        self._phase = 0.0        # palette rotation
        self._last_t = None
        self._preview = np.zeros((self.count, 3), dtype=np.uint8)
        self._event = threading.Event()
        self._thread = None
        self._lock = threading.Lock()

    # -- settings -------------------------------------------------------
    def _load(self) -> dict:
        settings = dict(DEFAULTS)
        try:
            saved = json.loads(self.settings_file.read_text(encoding="utf-8"))
            for key, value in saved.items():
                try:
                    settings[key] = validate_setting(key, value)
                except ValueError as e:
                    log.warning("Ignoring saved LED setting: %s", e)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, AttributeError) as e:
            log.warning("Could not read %s: %s", self.settings_file, e)
        return settings

    def update(self, changes: dict) -> dict:
        """Apply new settings. Nothing is changed if one of them is invalid."""
        checked = {k: validate_setting(k, v) for k, v in changes.items()}
        with self._lock:
            self.settings = {**self.settings, **checked}
            try:
                self.settings_file.write_text(
                    json.dumps(self.settings, indent=2), encoding="utf-8")
            except OSError as e:
                log.warning("Could not save LED settings: %s", e)
        self._apply_tracking()
        return self.settings

    def _apply_tracking(self) -> None:
        # only ask the Arduino for its position while it is actually needed
        self.com.set_position_tracking(self.settings["mode"] == "track")

    # -- rendering ------------------------------------------------------
    def led_index(self, angle_deg: float) -> float:
        """Ring position (in LEDs) that is next to the given table angle."""
        s = self.settings
        sign = -1 if s["reverse"] else 1
        return (sign * angle_deg + s["offset"]) / 360 * self.count % self.count

    def render(self, t: float) -> np.ndarray:
        """Colours of one frame, [N, 3] floats 0..1 before brightness."""
        s = self.settings
        dt = 0.0 if self._last_t is None else max(0.0, t - self._last_t)
        self._last_t = t
        n = self.count

        if s["mode"] == "off":
            return np.zeros((n, 3))
        if s["mode"] == "color":
            return np.tile(_hex_rgb(s["color"]), (n, 1))
        if s["mode"] == "palette":
            self._phase = (self._phase + dt * s["palette_speed"] / 1000) % 1
            x = np.arange(n) / n + self._phase
            if s["palette"] != "auto":
                return _sample(s["palette"], x)
            mix = 0.5 - 0.5 * math.cos(2 * math.pi * t / AUTO_PERIOD)
            return (1 - mix) * _sample("desert", x) + mix * _sample("oasis", x)

        # ball tracking
        frame = np.tile(_hex_rgb(s["track_bg_color"]) * s["track_bg"] / 100,
                        (n, 1))
        position = self.com.snapshot()["position"]
        if position is None:
            self._angle = None
            return frame
        target = position["phi_deg"]
        if self._angle is None:
            self._angle = target
        else:
            # the position only arrives twice a second: glide towards it the
            # short way around
            diff = (target - self._angle + 180) % 360 - 180
            self._angle = (self._angle + diff * min(1.0, dt * 4)) % 360

        dist = np.abs((np.arange(n) - self.led_index(self._angle) + n / 2) % n
                      - n / 2)
        half = s["track_width"] / 2
        weight = np.where(dist < half,
                          np.cos(dist / half * math.pi / 2) ** 2, 0)[:, None]
        return frame * (1 - weight) + _hex_rgb(s["track_color"]) * weight

    def step(self, t: float) -> None:
        """Render one frame and send it to the strip."""
        frame = self.render(t) * self.settings["brightness"] / 100
        self._preview = (frame * 255).round().astype(np.uint8)
        out = frame * self.max_brightness * self.CORRECTION * 255
        self.strip.show(out.round().astype(np.uint8))

    def status(self) -> dict:
        return {
            "mode": self.settings["mode"],
            "driver": self.strip.name,
            # for the ring on the web page
            "frame": self._preview.tobytes().hex(),
        }

    # -- thread ---------------------------------------------------------
    def _loop(self) -> None:
        failing = False
        while not self._event.wait(1 / self.FPS):
            try:
                self.step(time.monotonic())
                failing = False
            except Exception:
                if not failing:  # don't flood the log at 30 fps
                    log.exception("LED update failed")
                failing = True

    def start(self) -> None:
        if self._thread:
            return
        self._event.clear()
        self._apply_tracking()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="leds")
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread and switch the LEDs off."""
        self._event.set()
        if self._thread:
            self._thread.join()
            self._thread = None
        try:
            self.strip.show(np.zeros((self.count, 3), dtype=np.uint8))
            self.strip.close()
        except Exception:
            log.exception("Failed to switch off the LEDs")
