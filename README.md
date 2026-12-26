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

## Adding a pattern

Patterns live in `stlib/patterns.py`. A pattern declares its parameters and
how to build a `PathMaker`; the web page builds sliders, preview and the run
button from that automatically. See the module docstring and `RosePattern`.
Drawings from SVG files are picked up from `web/static/images/<name>/source.svg`.

## Tests

```
pytest
```
