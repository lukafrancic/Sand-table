"""
A software stand-in for the Arduino so the Python side and the web page can
be developed and tested without any hardware.

It implements the same public interface as :class:`stlib.serial_com.SerialCOM`
and mimics the firmware: positions are consumed from a queue one at a time,
``r`` is absolute, ``phi`` is relative, both axes move simultaneously and the
move time is set by the slower axis at the current speed.
"""
import logging
import math
import threading
import time
from queue import Empty, Queue

from .geometry import ANGLE_STEPS_RAD, MAX_SPEED_STEPS, RADIUS_STEPS_MM

log = logging.getLogger(__name__)


class SimulatedCOM:
    SIMULATED = True
    TICK = 0.02              # s, how often the thread wakes up
    MAX_SUBSTEP = 0.02       # s (simulated), largest integration step
    HOME_TIME = 1.0          # s, (scaled) time the fake homing takes
    TRAIL_MIN_DIST_MM = 0.5  # don't store trail points closer than this
    TRAIL_MAX_POINTS = 30000

    def __init__(self, time_scale: float = 1.0):
        self.time_scale = time_scale

        self._pos_queue: Queue = Queue(25)
        self._lock = threading.RLock()

        self._running = False       # start/stop (pause) state of the motors
        self._homed = False
        self._speed_pct = 100
        self._r = 0.0               # steps
        self._phi = 0.0             # steps, unbounded
        self._target = None         # (r, phi) of the move in progress
        self._move_from = None
        self._move_time = 0.0
        self._move_elapsed = 0.0
        self._homing_left = 0.0

        self._trail: list[tuple[float, float]] = []
        self._trail_base = 0        # index of _trail[0] in the full history
        self._trail_epoch = 0

        self._thread: threading.Thread | None = None
        self._event = threading.Event()

    # ------------------------------------------------------------------
    # Public interface (same as SerialCOM)
    # ------------------------------------------------------------------
    def send_pos(self, pos, timeout: float | None = 20) -> None:
        """Queue a [r, phi] move in steps. Raises queue.Full on timeout."""
        if len(pos) != 2:
            raise ValueError("Invalid position")
        self._pos_queue.put((int(pos[0]), int(pos[1])), block=True,
                            timeout=timeout)

    def update_speed(self, speed: int) -> None:
        if not isinstance(speed, int) or isinstance(speed, bool):
            raise TypeError(f"Speed must be an int not {type(speed)}!")
        if not 0 < speed <= 100:
            raise ValueError("Speed must be from 1 to 100 % of max speed")
        with self._lock:
            self._speed_pct = speed

    def home(self) -> None:
        with self._lock:
            self._clear_locked()
            self._homing_left = self.HOME_TIME
            self._homed = False

    def stop(self, clear: bool = False) -> None:
        with self._lock:
            self._running = False
            if clear:
                self._clear_locked()

    def start(self) -> None:
        with self._lock:
            self._running = True

    def begin_com(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._event.set()
        self._thread = threading.Thread(target=self._loop, daemon=True,
                                        name="sim-com")
        self._thread.start()

    def stop_com(self) -> None:
        self._event.clear()
        if self._thread:
            self._thread.join()
            self._thread = None

    def close(self) -> None:
        self.stop_com()

    def set_position_tracking(self, enabled: bool) -> None:
        pass  # the simulator always knows where the ball is

    # ------------------------------------------------------------------
    # Status / simulator-only helpers
    # ------------------------------------------------------------------
    def snapshot(self) -> dict:
        with self._lock:
            r_mm = self._r / RADIUS_STEPS_MM
            phi = self._phi / ANGLE_STEPS_RAD
            return {
                "simulated": True,
                "running": self._running,
                "homed": self._homed,
                "homing": self._homing_left > 0,
                "moving": self._target is not None,
                "speed": self._speed_pct,
                "queue_depth": self._pos_queue.qsize(),
                "position_supported": True,
                "position": {
                    "r_mm": round(r_mm, 2),
                    "phi_deg": round(math.degrees(phi) % 360, 2),
                    "x": round(r_mm * math.cos(phi), 2),
                    "y": round(r_mm * math.sin(phi), 2),
                },
            }

    def trail_since(self, since: int = 0, epoch: int | None = None) -> dict:
        """
        Incremental access to the drawn trail.

        :param since: number of trail points the caller already has
        :param epoch: epoch the caller got last time; a mismatch (trail was
            reset) makes the whole trail be returned again.
        """
        with self._lock:
            if epoch != self._trail_epoch or since < self._trail_base:
                since = self._trail_base
            pts = self._trail[since - self._trail_base:]
            return {
                "epoch": self._trail_epoch,
                "start": since,
                "points": [[round(x, 1), round(y, 1)] for x, y in pts],
            }

    def reset_trail(self) -> None:
        """Smooth the sand."""
        with self._lock:
            self._trail.clear()
            self._trail_base = 0
            self._trail_epoch += 1

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------
    def _clear_locked(self) -> None:
        while True:
            try:
                self._pos_queue.get_nowait()
            except Empty:
                break
        self._target = None

    def _xy(self) -> tuple[float, float]:
        r = self._r / RADIUS_STEPS_MM
        phi = self._phi / ANGLE_STEPS_RAD
        return r * math.cos(phi), r * math.sin(phi)

    def _add_trail(self) -> None:
        x, y = self._xy()
        if self._trail:
            lx, ly = self._trail[-1]
            if math.hypot(x - lx, y - ly) < self.TRAIL_MIN_DIST_MM:
                return
        self._trail.append((x, y))
        if len(self._trail) > self.TRAIL_MAX_POINTS:
            drop = len(self._trail) - self.TRAIL_MAX_POINTS
            del self._trail[:drop]
            self._trail_base += drop

    def _loop(self) -> None:
        last = time.monotonic()
        while self._event.is_set():
            time.sleep(self.TICK)
            now = time.monotonic()
            dt = (now - last) * self.time_scale
            last = now
            with self._lock:
                # sub-step so the trail stays smooth at any time scale
                while dt > 0:
                    self._step(min(dt, self.MAX_SUBSTEP))
                    dt -= self.MAX_SUBSTEP

    def _step(self, dt: float) -> None:
        # homing: slide r back to 0 and reset the angle reference
        if self._homing_left > 0:
            self._homing_left -= dt
            frac = max(0.0, self._homing_left) / self.HOME_TIME
            self._r *= frac
            if self._homing_left <= 0:
                self._r = 0.0
                self._phi = 0.0
                self._homed = True
            return

        if not self._running:
            return

        while dt > 0:
            if self._target is None:
                try:
                    r, dphi = self._pos_queue.get_nowait()
                except Empty:
                    return
                r = max(0, min(r, 251 * RADIUS_STEPS_MM))
                self._move_from = (self._r, self._phi)
                self._target = (r, self._phi + dphi)
                steps = max(abs(r - self._r), abs(dphi))
                speed = max(1.0, MAX_SPEED_STEPS * self._speed_pct / 100)
                self._move_time = steps / speed
                self._move_elapsed = 0.0

            remaining = self._move_time - self._move_elapsed
            used = min(dt, remaining)
            self._move_elapsed += used
            dt -= used

            frac = (self._move_elapsed / self._move_time
                    if self._move_time > 0 else 1.0)
            r0, p0 = self._move_from
            r1, p1 = self._target
            self._r = r0 + (r1 - r0) * frac
            self._phi = p0 + (p1 - p0) * frac
            self._add_trail()

            if frac >= 1.0:
                self._target = None

    def info(self) -> str:
        return f"Simulator (x{self.time_scale:g})"
