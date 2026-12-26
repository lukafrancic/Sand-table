import itertools
import logging
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from queue import Queue

from .geometry import MAX_SPEED_STEPS, moves_duration
from .path_maker import PathMaker

log = logging.getLogger(__name__)


@dataclass
class Job:
    """A PathMaker waiting for, or in the middle of, being sent."""
    id: int
    name: str
    pm: PathMaker
    total: int
    sent: int = 0
    state: str = "queued"  # queued | running | done | cancelled | failed
    error: str | None = None

    def to_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "total": self.total,
                "sent": self.sent, "state": self.state, "error": self.error}


class Worker:
    """
    Worker class that handles the given PathMakers and communication to the
    sand table.

    :param com: a SerialCOM or SimulatedCOM instance.
    """
    HISTORY = 5  # how many finished jobs to remember for the status

    def __init__(self, com):
        self.q_path: Queue[Job] = Queue()
        self.com = com
        self._event = threading.Event()
        self._thread_active = False
        self._lock = threading.Lock()
        # Makes "check for cancel + hand a move to the controller" atomic
        # with "cancel + clear the controller's queue", so a cancelled job
        # can't slip one last move in after the clear.
        self._send_lock = threading.Lock()
        self._ids = itertools.count(1)
        self._jobs: deque[Job] = deque(maxlen=20)  # newest last
        # Bumped on every cancel. A job only keeps sending while the value it
        # started with is unchanged, so there is no flag to race on.
        self._generation = 0

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    def add_PathMaker(self, item: PathMaker, name: str = "Path") -> Job:
        total = getattr(item, "total_moves", 0)
        job = Job(id=next(self._ids), name=name, pm=item, total=total)
        with self._lock:
            self._jobs.append(job)
        self.q_path.put(job)
        log.info("Queued '%s' (%d moves)", name, total)
        return job

    def _cancel_jobs(self) -> None:
        with self._lock:
            self._generation += 1
            for job in self._jobs:
                if job.state in ("queued", "running"):
                    job.state = "cancelled"
        while True:
            try:
                self.q_path.get_nowait()
                self.q_path.task_done()
            except queue.Empty:
                break

    def home(self):
        # the controller drops its buffer on homing, so queued paths are void
        with self._send_lock:
            self._cancel_jobs()
            self.com.home()

    def stop(self, clear: bool = False):
        with self._send_lock:
            if clear:
                self._cancel_jobs()
            self.com.stop(clear)

    def start(self):
        self.com.start()

    def update_speed(self, speed: int):
        self.com.update_speed(speed)

    # ------------------------------------------------------------------
    # Status
    # ------------------------------------------------------------------
    def status(self) -> dict:
        st = self.com.snapshot()
        with self._lock:
            jobs = [j.to_dict() for j in self._jobs]
        active = [j for j in jobs if j["state"] in ("queued", "running")]
        finished = [j for j in jobs if j["state"] not in ("queued", "running")]
        st["jobs"] = active + finished[-self.HISTORY:][::-1]
        st["busy"] = bool(active)
        return st

    def estimate_seconds(self, pm: PathMaker) -> float:
        """Estimated drawing time of a path at the current speed."""
        speed = max(1, self.com.snapshot()["speed"])
        return moves_duration(pm.moves(), speed_steps=MAX_SPEED_STEPS * speed / 100)

    # ------------------------------------------------------------------
    # Thread
    # ------------------------------------------------------------------
    def _send_job(self, job: Job) -> None:
        with self._lock:
            gen = self._generation
            if job.state == "cancelled":
                return
            job.state = "running"

        try:
            for val in job.pm:
                while True:
                    with self._send_lock:
                        if gen != self._generation or not self._event.is_set():
                            return
                        try:
                            self.com.send_pos(val, timeout=0)
                            break
                        except queue.Full:
                            pass
                    time.sleep(0.02)  # table is busy, retry (and re-check)
                job.sent += 1
            with self._lock:
                if job.state == "running":
                    job.state = "done"
            log.info("Path '%s' fully added to pos queue", job.name)
        except Exception as e:
            log.exception("Failed to send path '%s'", job.name)
            job.state = "failed"
            job.error = str(e)

    def _position_worker(self):
        while self._event.is_set():
            try:
                job = self.q_path.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._send_job(job)
            finally:
                self.q_path.task_done()

    def start_worker(self):
        if self._thread_active:
            log.info("Thread already active")
            return

        self._worker_thread = threading.Thread(
            target=self._position_worker, daemon=True, name="path-worker")
        self._event.set()
        self._worker_thread.start()
        self._thread_active = True
        self.com.begin_com()
        log.info("Started workers")

    def end_workers(self):
        if not self._thread_active:
            log.info("Thread not active")
            return

        self._event.clear()
        self.com.stop_com()
        self._worker_thread.join()
        self._thread_active = False

