import logging

from .config import Config
from .serial_com import SerialCOM
from .sim_com import SimulatedCOM

log = logging.getLogger(__name__)


def create_com(cfg: Config):
    """
    Create the motion controller link described by the config.

    mode "serial" raises ConnectionError if the port can't be opened, "auto"
    falls back to the simulator in that case.
    """
    if cfg.mode == "simulator":
        return SimulatedCOM(time_scale=cfg.simulator.time_scale)

    try:
        return SerialCOM(cfg.serial.port, baudrate=cfg.serial.baudrate,
                         phi_steps_per_turn=cfg.serial.phi_steps_per_turn)
    except ConnectionError as e:
        if cfg.mode != "auto":
            raise
        log.warning("%s -> falling back to the simulator", e)
        return SimulatedCOM(time_scale=cfg.simulator.time_scale)
