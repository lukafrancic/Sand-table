#!/bin/bash
# This is a start script template. This gets run after the PI boots.
# Create a copy of this file and rename to start_script
# Serial port / mode are configured in config.toml (or config.local.toml).
cd /home/pi/Sand-table
source .venv/bin/activate

exec python run.py
