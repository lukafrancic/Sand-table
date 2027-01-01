import logging
import math
import time
from queue import Queue
from enum import Enum, auto
import threading
from typing import TypedDict

from .geometry import RADIUS_STEPS_MM

log = logging.getLogger(__name__)


class MsgType(Enum):
    none = b"\x60"
    headerA = b"\x61" # a
    headerB = b"\x62" # b
    position = b"\x63" # c
    speed = b"\x64" # d
    start = b"\x65" # e
    stop = b"\x66" # f
    clear = b"\x67" # g
    home = b"\x68" # h
    confirmRec = b"\x69" # i
    failedRec = b"\x70" #j
    getRBuffSize = b"\x71"
    sendRBuffSize = b"\x72"
    bufferFull = b"\x73"
    getPos = b"\x74"
    sendPos = b"\x75"


class SerialStates(Enum):
    read_header = auto()
    read_msg = auto()
    read_data = auto()


class SendPacket(TypedDict):
    msg: bytes
    msg_arr: bytes


class SerialCOM:
    SIMULATED = False
    BAUDRATE = 115200
    LOOP_SLEEP_TIME = 0.05 # s
    HEADER = MsgType.headerA.value + MsgType.headerB.value
    BUFF_FULL_TIMEOUT = 1
    MAX_SPEED = 1000 # steps per sec

    POS_INTERVAL = 0.5 # s, how often the position is requested at most

    def __init__(self, COM: str, baudrate: int = BAUDRATE,
                 phi_steps_per_turn: int = 26500):
        try:
            import serial  # imported here so the simulator works without it
        except ImportError as e:
            raise ConnectionError("pyserial is not installed") from e

        self._port_name = COM
        try:
            self._serial = serial.Serial(COM, baudrate=baudrate, timeout=2)
        except Exception as e:
            raise ConnectionError(f"Failed to open serial port {COM}: {e}") from e
        self._serial.flush()
        # wait a bit to establish COM
        time.sleep(1)

        self._pos_queue: Queue[bytes] = Queue(25)
        self._msg_queue: Queue[SendPacket] = Queue(25)

        self._ser_state = SerialStates.read_header
        self._last_msg = MsgType.confirmRec.value
        self._header_buff = [0, 0]
        self._is_running = False
        self._active_pos = False
        self._cur_pos = None
        self._last_pos_time = time.monotonic()
        self._clear_pos_queue = False
        # the firmware doesn't report these, so we track what we last told it
        self._cmd_running = False
        self._cmd_homed = False
        self._speed_pct = 100
        # ball position, only polled while somebody needs it
        self._phi_steps_per_turn = phi_steps_per_turn
        self._track_position = False
        self._position = None          # (r, phi) in steps
        self._position_supported = None  # None until the firmware answered
        self._next_pos_request = 0.0


    def _add_item(self, msg: bytes):
        packet = SendPacket(msg=msg[2], msg_arr=msg)

        self._msg_queue.put(packet)
        

    def send_pos(self, pos: list[int, int], timeout: float | None = 20) -> None:
        """
        Adds the new position to a queue. The main loop handles the msg
        transaction.

        :param pos: list of [r, phi] as position in steps. R and Phi must be
            as int32!
        :param timeout: how long to wait for a free slot in the queue. Raises
            queue.Full when it runs out.

        """
        if len(pos) != 2:
            raise ValueError("Invalid position")
        # if not (isinstance(pos[0], (int, np.int32)) and 
        # isinstance(pos[1], (int, np.int32))):
        #     raise ValueError("Values must be ints")
        r = int(pos[0])
        phi = int(pos[1])

        pos_r = r.to_bytes(4, "big", signed=True)
        pos_phi = phi.to_bytes(4, "big", signed=True)

        msg = self.HEADER + MsgType.position.value + pos_r + pos_phi

        self._pos_queue.put(msg, block=True, timeout=timeout)


    def update_speed(self, speed: int) -> None:
        """
        Update the speed value on the sand table. Adds the msg to the msg 
        queue.

        :param speed: speed is defined as % of max speed of 1000 steps/s
        :param speed: speed is defined as steps per second as a uint16
        """

        if not isinstance(speed, int) or isinstance(speed, bool):
            raise TypeError(f"Speed must be an int not {type(speed)}!")
        
        if not 0 < speed <= 100:
            raise ValueError("Speed must be from 1 to 100% of max speed")
        
        self._speed_pct = speed
        speed = int(self.MAX_SPEED*speed/100)
        val = speed.to_bytes(2, "big", signed=False)

        msg = self.HEADER + MsgType.speed.value + val

        self._add_item(msg)


    def home(self) -> None:
        """
        Send a command to home the sand table.
        """
        msg = self.HEADER + MsgType.home.value
        self._add_item(msg)
        # the firmware drops its buffer when homing, so do we
        self._clear_pos_queue = True
        self._cmd_homed = True

    
    def is_homed(self) -> bool:
        """
        Is the sand table homed?
        """
        #TODO
        pass


    def stop(self, clear: bool = False) -> None:
        """
        Stop the sand table.

        :param clear: whether to clear the position queue.
        """
        msg = self.HEADER + MsgType.stop.value
        self._add_item(msg)
        self._cmd_running = False

        if clear:
            msg = self.HEADER + MsgType.clear.value
            self._add_item(msg)
            self._clear_pos_queue = True

    
    def start(self) -> None:
        """
        Start the sand table.
        """
        msg = self.HEADER + MsgType.start.value
        self._add_item(msg)
        self._cmd_running = True


    def _loop(self) -> None:
        """
        We need a start off sequence -> is homed, stopped, buffer status

        state machine to keep track?

        let's just first see if this shit even works as expected.

        fokus... rabis posiljat msge in jih sproti tudi pobirati
        """
        
        if self._serial.in_waiting > 0:
            rec = self._serial.read_all()
            log.info("Ignoring msgs available at startup: %r", rec)

        log.debug("Starting the loop")
        while self._event.is_set():
            self._serial_send_postion()
            self._serial_send_msg()
            self._poll_position()

            if self._clear_pos_queue:
                while not self._pos_queue.empty():
                    _ = self._pos_queue.get()
                    self._pos_queue.task_done()
                self._clear_pos_queue = False

            time.sleep(self.LOOP_SLEEP_TIME)


    def _serial_send_postion(self):
        if self._pos_queue.empty() and not self._active_pos:
            return
    
        if self._active_pos:
            t_ = time.monotonic()
            if (t_ - self._last_pos_time) < self.BUFF_FULL_TIMEOUT:
                return
        else:
            self._cur_pos = self._pos_queue.get()

        log.debug("Sending msg: %r", self._cur_pos)
        self._serial.write(self._cur_pos)

        ret = self._serial.read_until(self.HEADER, size=2)
        if not ret:
            log.debug("Response pos timed out!")
            return

        msg = self._serial.read(1)
        if not msg:
            log.debug("Response pos timed out!")
            return
        
        match msg:
            case MsgType.confirmRec.value:
                self._active_pos = False
                self._pos_queue.task_done()
                # log.debug("Msg confirmed %r", msg)
            case MsgType.failedRec.value:
                # log.debug("Pos was denied")
                self._active_pos = True
            case MsgType.bufferFull.value:
                # log.debug("Buffer is full -> resend msg")
                self._active_pos = True
            case _:
                log.warning("Received unexpected return pos msg %r", msg)
                #TODO kaj res naredit v tem primeru?
                self._pos_queue.task_done()

        self._last_pos_time = time.monotonic()


    def set_position_tracking(self, enabled: bool) -> None:
        """Start or stop asking the table where the ball is."""
        if enabled and not self._track_position:
            self._position_supported = None  # try again, may be reflashed
            self._next_pos_request = 0.0
        if not enabled:
            self._position = None
        self._track_position = enabled


    def _poll_position(self) -> None:
        if not self._track_position or self._position_supported is False:
            return
        now = time.monotonic()
        if now < self._next_pos_request:
            return
        self._next_pos_request = now + self.POS_INTERVAL

        # drop anything left over from an earlier, late reply
        self._serial.reset_input_buffer()
        self._serial.write(self.HEADER + MsgType.getPos.value)
        ret = self._serial.read_until(self.HEADER, size=2)
        msg = self._serial.read(1) if ret == self.HEADER else b""

        if msg == MsgType.sendPos.value:
            data = self._serial.read(8)
            if len(data) == 8:
                self._position = (
                    int.from_bytes(data[:4], "big", signed=True),
                    int.from_bytes(data[4:], "big", signed=True))
                self._position_supported = True
                return
        elif msg == MsgType.failedRec.value:
            log.warning("The Arduino firmware doesn't know getPos, upload "
                        "the current SandTableArduino sketch")
            self._position_supported = False
        self._position = None


    def _position_dict(self) -> dict | None:
        position = self._position
        if position is None:
            return None
        r_mm = position[0] / RADIUS_STEPS_MM
        turn = self._phi_steps_per_turn
        phi_deg = (position[1] % turn) / turn * 360
        phi = math.radians(phi_deg)
        return {"r_mm": round(r_mm, 2), "phi_deg": round(phi_deg, 2),
                "x": round(r_mm * math.cos(phi), 2),
                "y": round(r_mm * math.sin(phi), 2)}


    def _serial_send_msg(self):
        if self._msg_queue.empty():
            return
        
        item = self._msg_queue.get()
        log.debug("Sending msg: %r", item["msg_arr"])
        self._serial.write(item["msg_arr"])

        ret = self._serial.read_until(self.HEADER, size=2)
        if not ret:
            log.debug("Response msg time out")
            return
        msg = self._serial.read(1)
        if not msg:
            log.debug("Reponse msg timed out!")
            self._msg_queue.task_done()
            return

        match msg:
            case MsgType.confirmRec.value:
                log.debug("Msg confirmed %r", msg)
                self._msg_queue.task_done()
                return
            case MsgType.failedRec.value:
                log.debug("Msg was denied")
                #TODO send a retry msg?
                self._msg_queue.task_done()
                return
            case MsgType.sendRBuffSize.value:
                ret = self._serial.read(1)
                if not ret:
                    log.debug("Failed to receive buff size")
                self._buffsize = int.from_bytes(ret, "big")
                self._msg_queue.task_done()
                return
            case _:
                log.warning("Received unexpected return msg %r", msg)
                self._msg_queue.task_done()


    def snapshot(self) -> dict:
        """Status as far as it is known. The firmware reports no position."""
        return {
            "simulated": False,
            "running": self._cmd_running,
            "homed": self._cmd_homed,
            "homing": False,
            "moving": None,
            "speed": self._speed_pct,
            "queue_depth": self._pos_queue.qsize(),
            "position": self._position_dict(),
            "position_supported": self._position_supported,
        }

    def info(self) -> str:
        return f"Serial {self._port_name}"

    def close(self):
        self.stop_com()
        self._serial.close()


    def begin_com(self):
        if self._is_running:
            log.debug("The loop is already started")
            return
        
        self._thread = threading.Thread(target=self._loop)
        self._event = threading.Event()
        self._event.set()
        self._thread.start()
        self._is_running = True

    
    def stop_com(self):
        if not self._is_running:
            log.debug("The loop is not active")
            return
        
        self._event.clear()
        self._thread.join()
        self._is_running = False
