"""
Configuration loading.

Order of precedence (last wins):
    config.toml  ->  config.local.toml  ->  environment variables
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
MODES = ("serial", "simulator", "auto")


@dataclass
class SerialConfig:
    port: str = "COM10"
    baudrate: int = 115200
    phi_steps_per_turn: int = 26500


@dataclass
class SimulatorConfig:
    time_scale: float = 5.0


@dataclass
class ServerConfig:
    host: str = "0.0.0.0"
    port: int = 8000
    shutdown_command: str = "sudo shutdown -h now"
    drawings_dir: str = "user_patterns"


@dataclass
class LedConfig:
    driver: str = "auto"
    count: int = 273
    spi_bus: int = 0
    spi_device: int = 0
    color_order: str = "GRB"
    max_brightness: float = 0.4
    settings_file: str = "led_settings.json"


@dataclass
class Config:
    mode: str = "serial"
    serial: SerialConfig = field(default_factory=SerialConfig)
    simulator: SimulatorConfig = field(default_factory=SimulatorConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    leds: LedConfig = field(default_factory=LedConfig)


def _merge(obj, data: dict, where: str = "") -> None:
    """Copy values from a parsed TOML dict onto a dataclass instance."""
    known = {f.name for f in fields(obj)}
    for key, value in data.items():
        if key not in known:
            raise ValueError(f"Unknown config key '{where}{key}'")
        cur = getattr(obj, key)
        if is_dataclass(cur):
            if not isinstance(value, dict):
                raise ValueError(f"Config section '{where}{key}' must be a table")
            _merge(cur, value, f"{where}{key}.")
        else:
            setattr(obj, key, type(cur)(value))


def _read(path: Path, cfg: Config) -> None:
    with open(path, "rb") as f:
        _merge(cfg, tomllib.load(f))


def load_config(path: str | os.PathLike | None = None) -> Config:
    """
    Load the configuration.

    :param path: explicit config file. Defaults to $SANDTABLE_CONFIG or the
        config.toml in the repository root (plus config.local.toml if present).
    """
    cfg = Config()

    path = path or os.environ.get("SANDTABLE_CONFIG")
    if path:
        _read(Path(path), cfg)
    else:
        for name in ("config.toml", "config.local.toml"):
            candidate = ROOT_DIR / name
            if candidate.exists():
                _read(candidate, cfg)

    if os.environ.get("SANDTABLE_MODE"):
        cfg.mode = os.environ["SANDTABLE_MODE"].strip().lower()
    if os.environ.get("SANDTABLE_COM"):
        cfg.serial.port = os.environ["SANDTABLE_COM"].strip()

    if cfg.mode not in MODES:
        raise ValueError(f"Config 'mode' must be one of {MODES}, got '{cfg.mode}'")
    if cfg.simulator.time_scale <= 0:
        raise ValueError("simulator.time_scale must be > 0")

    if cfg.leds.driver not in ("auto", "spi", "sim"):
        raise ValueError("leds.driver must be 'auto', 'spi' or 'sim'")
    if sorted(cfg.leds.color_order) != ["B", "G", "R"]:
        raise ValueError("leds.color_order must be a permutation of RGB")
    if not 0 <= cfg.leds.max_brightness <= 1:
        raise ValueError("leds.max_brightness must be between 0 and 1")

    return cfg
