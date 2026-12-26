"""
Start the sand table web server.

    python run.py                 # use config.toml
    python run.py --simulate      # no Arduino needed, software table
    python run.py --com COM4      # override the serial port
    python run.py --reload        # restart on code changes (development)
"""
import argparse
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--simulate", action="store_true",
                    help="use the built in simulator instead of the Arduino")
    ap.add_argument("--com", help="serial port, overrides the config file")
    ap.add_argument("--config", help="path to an alternative config file")
    ap.add_argument("--host", help="overrides server.host")
    ap.add_argument("--port", type=int, help="overrides server.port")
    ap.add_argument("--reload", action="store_true", help="auto reload")
    args = ap.parse_args()

    # the app loads the config itself (also under --reload), so pass the
    # overrides on through the environment
    if args.config:
        os.environ["SANDTABLE_CONFIG"] = str(Path(args.config).resolve())
    if args.simulate:
        os.environ["SANDTABLE_MODE"] = "simulator"
    if args.com:
        os.environ["SANDTABLE_COM"] = args.com

    from stlib.config import load_config
    cfg = load_config()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    import uvicorn
    uvicorn.run("main:app", app_dir=str(ROOT / "web"),
                host=args.host or cfg.server.host,
                port=args.port or cfg.server.port,
                reload=args.reload,
                reload_dirs=([str(ROOT / "web"), str(ROOT / "stlib")]
                             if args.reload else None))


if __name__ == "__main__":
    main()
