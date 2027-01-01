# Sand-table
Python and Arduino code to control a homemade sand table with a polar CS based kinematics design.

<img src="data/img_sand_table.jpg" style="width: 60%">

The whole thing is curently still in developlemnt.

The device currently supports basic web access for giving predefined parametric drawing paths.

<img src="data/webpage_preview.png" style="width: 60%">

## Running

```
pip install -r req.txt
python run.py --simulate     # no Arduino needed, open http://localhost:8000
python run.py                # real table, serial port from config.toml
```

The page shows a live view of the table. With `--simulate` a software table
draws the trail in the browser, so the whole stack can be developed without
hardware.

## Configuration

`config.toml` holds the defaults (controller `mode`, serial port, server port,
shutdown command). To change something for one machine only, create
`config.local.toml` (git-ignored) with just those keys, e.g.

```toml
[serial]
port = "/dev/ttyACM0"
```

Env vars `SANDTABLE_MODE` (`serial` / `simulator` / `auto`) and `SANDTABLE_COM`
override both files, as do `run.py --simulate` and `run.py --com COM4`.

## Daemon setup

We want the RPi to run the web server on each boot, so we set up a daemon.
The commands below assume the repository is in `/home/pi/Sand-table` and the
user is `pi`. It needs Python 3.11 or newer.

Create the virtual environment and install the requirements:
```
cd /home/pi/Sand-table
python3 -m venv .venv
source .venv/bin/activate
pip install -r req.txt
```

Create a copy of the start script template:
```
cp start_script_template.sh start_script.sh
```
Edit the path to the working folder if yours is different:
```
nano start_script.sh
```
Make the script executable so the service can call it:
```
chmod +x /home/pi/Sand-table/start_script.sh
```

Now create the `systemd` service:
```
sudo cp sandtable_template.service /etc/systemd/system/sandtable.service
sudo nano /etc/systemd/system/sandtable.service
```
Make sure the username and the paths to the working directory are correct for
your Pi.

Enable and start the service:
```
sudo systemctl daemon-reload
sudo systemctl enable sandtable.service
sudo systemctl start sandtable.service
```

### Restarting and stopping

Restart the service after a software update or a config change:
```
sudo systemctl restart sandtable.service
```
If you edited the `.service` file itself, run `sudo systemctl daemon-reload`
before restarting.

Stop the service (it starts again on the next boot):
```
sudo systemctl stop sandtable.service
```
Stop it from starting on boot:
```
sudo systemctl disable sandtable.service
```

Check the status and follow the logs:
```
systemctl status sandtable.service
journalctl -u sandtable.service -f
```

## Git updates

To update the scripts from git:
```
cd /home/pi/Sand-table
git pull origin main
sudo systemctl restart sandtable.service
```
If the requirements changed, run `pip install -r req.txt` inside the virtual
environment before restarting.

If you changed files on the Pi and want to revert them:
```
git fetch origin main
git reset --hard origin/main
```
**Warning:** `reset --hard` discards all local changes to tracked files,
including edits to `config.toml`. Keep machine settings in `config.local.toml`,
which is not touched.

## Adding a pattern

Patterns live in `stlib/patterns.py`. A pattern declares its parameters and
how to build a `PathMaker`; the web page builds sliders, preview and the run
button from that automatically. See the module docstring and `RosePattern`.
Drawings from SVG files are picked up from `web/static/images/<name>/source.svg`.

## Tests

```
pytest
```

## Lighting

The WS2812B strip is driven by the Pi itself: data on **GPIO10** (SPI MOSI) and
a common ground with the strip's power supply.

One time setup on the Pi:

```
sudo raspi-config nonint do_spi 0     # enable SPI, then reboot
sudo apt update && sudo apt install -y python3-dev build-essential   # needed to build spidev
pip install -r req.txt
```

The user running the server needs to be in the `spi` group (the default `pi`
user is). On a Pi 3 or 4, if the colours flicker, add `core_freq=500` and
`core_freq_min=500` (Pi 3: 250) to `config.txt`, so the SPI clock stays constant.

Modes (chosen on the web page): off, single color, palette and ball tracking.
Tracking asks the Arduino for the position twice a second, which needs the
current `SandTableArduino` sketch.

