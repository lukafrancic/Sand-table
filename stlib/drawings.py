"""
Patterns drawn by users on the web page, stored as one SVG file each.

Only files in this folder can be deleted from the page, the drawings shipped
in ``web/static/images`` are never touched.
"""
import logging
import re
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

from . import patterns
from .geometry import ANGLE_STEPS_RAD
from .load_svg import get_pts_from_svg

log = logging.getLogger(__name__)

SVG_NS = "http://www.w3.org/2000/svg"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
MAX_POINTS = 5000
MAX_NAME = 40
_ID = re.compile(r"user_[a-z0-9_]+")


class UserPattern(patterns.SvgPattern):
    deletable = True
    description = "Your drawing. It is shown upright right after homing."

    def __init__(self, svg_file: Path, label: str):
        super().__init__(svg_file.stem, svg_file)
        self.label = label
        self.description = UserPattern.description

    def points(self):
        # svg has y pointing down, the table up
        return super().points() * (1, -1)

    def build(self, values, seed=None):
        pm = super().build(values, seed)
        # moves are relative, so without this the drawing would be turned to
        # make its first point lie at angle 0
        x, y = self.points()[0]
        pm.positions[0, 1] = int(round(np.arctan2(y, x) * ANGLE_STEPS_RAD))
        return pm


def _file_for(folder: Path, name: str) -> Path:
    """user_<name>.svg, numbered if that already exists."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore")
    slug = re.sub(r"[^a-z0-9]+", "_", plain.decode().lower()).strip("_")
    stem = "user_" + (slug or "drawing")
    path, number = folder / f"{stem}.svg", 2
    while path.exists():
        path, number = folder / f"{stem}_{number}.svg", number + 1
    return path


def _check(name: str, points) -> tuple[str, np.ndarray]:
    name = "".join(c for c in str(name) if c.isprintable()).strip()
    if not 1 <= len(name) <= MAX_NAME:
        raise ValueError(f"The name must have 1 to {MAX_NAME} characters")
    try:
        pts = np.array(points, dtype=float)
    except (TypeError, ValueError):
        raise ValueError("Points must be a list of [x, y] pairs") from None
    if pts.ndim != 2 or pts.shape[1] != 2 or not 2 <= len(pts) <= MAX_POINTS:
        raise ValueError(f"A drawing must have 2 to {MAX_POINTS} points")
    if not np.all(np.isfinite(pts)) \
            or np.hypot(*pts.T).max() > patterns.R_MAX_MM:
        raise ValueError(f"The drawing must stay within {patterns.R_MAX_MM} mm")
    return name, pts


def save(folder: Path, name: str, points) -> UserPattern:
    """
    Store a drawing and register it.

    :param points: [[x, y], ...] in mm around the table center, y upwards
    """
    name, pts = _check(name, points)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)

    ET.register_namespace("", SVG_NS)
    ET.register_namespace("inkscape", INKSCAPE_NS)
    r = patterns.R_MAX_MM
    svg = ET.Element(f"{{{SVG_NS}}}svg", {
        "viewBox": f"{-r} {-r} {2 * r} {2 * r}",
        "width": f"{2 * r}mm", "height": f"{2 * r}mm"})
    ET.SubElement(svg, f"{{{SVG_NS}}}title").text = name
    d = "M " + " L ".join(f"{x:.2f},{-y:.2f}" for x, y in pts)
    ET.SubElement(svg, f"{{{SVG_NS}}}path", {
        f"{{{INKSCAPE_NS}}}label": "img_path", "d": d,
        "fill": "none", "stroke": "black"})

    path = _file_for(folder, name)
    ET.ElementTree(svg).write(path, encoding="utf-8", xml_declaration=True)
    return patterns.register(UserPattern(path, name))


def load(folder: Path) -> None:
    """Register all saved drawings, oldest first."""
    for p in patterns.all_patterns():
        if isinstance(p, UserPattern):
            patterns.unregister(p.id)
    folder = Path(folder)
    if not folder.is_dir():
        return
    for path in sorted(folder.glob("user_*.svg"), key=lambda f: f.stat().st_mtime):
        if not _ID.fullmatch(path.stem):
            continue
        try:
            title = ET.parse(path).getroot().findtext(f"{{{SVG_NS}}}title")
        except (ET.ParseError, OSError) as e:
            log.warning("Skipping drawing %s: %s", path.name, e)
            continue
        patterns.register(UserPattern(path, title or path.stem))


def delete(pattern_id: str) -> None:
    pattern = patterns.get_pattern(pattern_id)
    if not isinstance(pattern, UserPattern):
        raise PermissionError("Only your own drawings can be deleted")
    pattern.svg_file.unlink(missing_ok=True)
    patterns.unregister(pattern_id)
