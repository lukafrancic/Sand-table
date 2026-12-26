"""
Pattern registry.

A *pattern* is something the user can pick on the web page: it declares its
parameters (so the page can build the form automatically) and knows how to
turn parameter values into a :class:`~stlib.path_maker.PathMaker`.

Adding a new parametric pattern is just::

    class MyPattern(Pattern):
        id = "my_pattern"
        label = "My pattern"
        params = (
            Param("size", "Size", default=100, min=10, max=250, unit="mm"),
        )

        def build(self, values, seed=None):
            pts = ...  # np.ndarray [N, 2] in mm (x, y)
            return PathMaker(pts, eps=None, num_iterations=1)

    register(MyPattern())

and it shows up on the page with sliders, preview and run button.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .load_svg import get_pts_from_svg
from .path_maker import PathMaker, RandomLines, SpiralAboutCenter

R_MAX_MM = 250


@dataclass(frozen=True)
class Param:
    """Description of one user adjustable parameter."""
    name: str
    label: str
    default: float
    min: float
    max: float
    step: float = 1
    unit: str = ""
    kind: str = "int"  # "int" or "float"
    # ((value, label), ...) shows a dropdown instead of a slider
    choices: tuple = ()

    def coerce(self, value):
        """Validate a raw value from the client and convert it."""
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"'{self.label}' must be a number") from None
        if not math.isfinite(number):
            raise ValueError(f"'{self.label}' must be a finite number")
        if self.choices and number not in [v for v, _ in self.choices]:
            raise ValueError(f"'{self.label}' has no option {number:g}")
        if not self.min <= number <= self.max:
            raise ValueError(
                f"'{self.label}' must be between {self.min:g} and {self.max:g}")
        return int(round(number)) if self.kind == "int" else number

    def to_dict(self) -> dict:
        return {
            "name": self.name, "label": self.label, "default": self.default,
            "min": self.min, "max": self.max, "step": self.step,
            "unit": self.unit, "kind": self.kind,
            "choices": [{"value": v, "label": t} for v, t in self.choices],
        }


class Pattern:
    """Base class for everything that can be drawn."""
    id: str = ""
    label: str = ""
    description: str = ""
    params: tuple[Param, ...] = ()
    # True if build() uses the seed. The page then offers a "shuffle" button
    # and sends the same seed for preview and run so they match.
    randomized: bool = False

    def defaults(self) -> dict:
        return {p.name: p.default for p in self.params}

    def parse(self, raw: dict | None) -> dict:
        """Fill in defaults, validate and convert client supplied values."""
        raw = raw or {}
        unknown = set(raw) - {p.name for p in self.params}
        if unknown:
            raise ValueError(f"Unknown parameter(s): {', '.join(sorted(unknown))}")
        return {p.name: p.coerce(raw.get(p.name, p.default))
                for p in self.params}

    def build(self, values: dict, seed: int | None = None) -> PathMaker:
        raise NotImplementedError

    def to_dict(self) -> dict:
        return {
            "id": self.id, "label": self.label,
            "description": self.description,
            "randomized": self.randomized,
            "params": [p.to_dict() for p in self.params],
        }


# ---------------------------------------------------------------------------
# Built-in patterns
# ---------------------------------------------------------------------------
class SpiralPattern(Pattern):
    id = "spiral"
    label = "Spiral"
    description = "Spiral winding between two radii."
    params = (
        Param("r0", "Start radius", 0, 0, R_MAX_MM, 5, "mm"),
        Param("r1", "End radius", 240, 0, R_MAX_MM, 5, "mm"),
        Param("rotations", "Rotations", 20, 1, 100, 1),
    )

    def build(self, values, seed=None):
        return SpiralAboutCenter(r0=values["r0"], r1=values["r1"],
                                 num_revolutions=values["rotations"])


class RandomLinesPattern(Pattern):
    id = "lines"
    label = "Random lines"
    description = "Random walk of straight segments."
    randomized = True
    params = (
        Param("num_pts", "Segments", 20, 2, 200, 1),
    )

    def build(self, values, seed=None):
        return RandomLines(num_pts=values["num_pts"], seed=seed)


class RosePattern(Pattern):
    id = "rose"
    label = "Rose"
    description = "Rose curve r = R·cos(k·θ). Odd k gives k petals, even k 2k."
    params = (
        Param("petals", "k (petal factor)", 5, 1, 12, 1),
        Param("radius", "Radius", 220, 20, R_MAX_MM, 5, "mm"),
        Param("rotations", "Repeats", 1, 1, 20, 1),
        Param("rotate", "Turn per repeat", 15, 0, 180, 1, "°"),
    )

    def build(self, values, seed=None):
        k = values["petals"]
        # odd k closes after pi, even k after 2*pi
        span = np.pi if k % 2 else 2 * np.pi
        theta = np.linspace(0, span, 90 * k + 1)
        r = values["radius"] * np.cos(k * theta)
        pts = np.column_stack((r * np.cos(theta), r * np.sin(theta)))
        return PathMaker(pts, eps=None, rot_angle=values["rotate"],
                         num_iterations=values["rotations"])


CIRCLE = 0
SHAPES = ((CIRCLE, "Circle"), (3, "Triangle"), (4, "Square"), (5, "Pentagon"),
          (6, "Hexagon"), (7, "Heptagon"), (8, "Octagon"), (9, "Nonagon"),
          (10, "Decagon"), (11, "Hendecagon"), (12, "Dodecagon"))


class PolygonPattern(Pattern):
    """Nested polygons (or circles) that grow while they rotate."""
    id = "polygon"
    label = "Polygons"
    description = "Regular polygons or circles, scaled and turned step by step."
    params = (
        Param("sides", "Shape", 4, CIRCLE, 12, choices=SHAPES),
        Param("r_start", "First radius", 28, 5, R_MAX_MM, 1, "mm"),
        Param("r_end", "Last radius", 249, 5, R_MAX_MM, 1, "mm"),
        Param("count", "Number of shapes", 45, 1, 100),
        Param("turn", "Turn per shape", 9, -45, 45, 1, "°"),
    )

    def build(self, values, seed=None):
        sides = values["sides"]
        # A circle around the center is exact with any point spacing below
        # 180°, the table only has to rotate.
        corners = sides or 8
        # one closed outline at angle 0, traversed clockwise
        outline = -np.linspace(0, 2 * np.pi, corners + 1)

        radii = np.linspace(values["r_start"], values["r_end"],
                            values["count"])
        pts = []
        for i, radius in enumerate(radii):
            theta = outline - i * np.radians(values["turn"])
            pts.append(radius * np.column_stack((np.cos(theta),
                                                 np.sin(theta))))

        # polygon edges have to be subdivided, otherwise the polar motion
        # bends them into arcs
        return PathMaker(np.vstack(pts), eps=1 if sides else None,
                         rot_angle=0, num_iterations=1)


class SvgPattern(Pattern):
    """A drawing from an svg file with a path labelled ``img_path``."""
    params = (
        Param("rotations", "Repeats", 1, 1, 200, 1),
        Param("rotate", "Turn per repeat", 10, 0, 180, 1, "°"),
    )

    def __init__(self, id: str, svg_file: Path, label: str | None = None):
        self.id = id
        self.label = label or id.replace("_", " ").title()
        self.description = "Drawing from an SVG file."
        self.svg_file = Path(svg_file)

    def build(self, values, seed=None):
        pts = np.array(get_pts_from_svg(str(self.svg_file)))
        if pts.size == 0:
            raise ValueError(f"No usable path found in {self.svg_file.name}")
        return PathMaker(pts, eps=1, rot_angle=values["rotate"],
                         num_iterations=values["rotations"])


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
_REGISTRY: dict[str, Pattern] = {}


def register(pattern: Pattern) -> Pattern:
    if not pattern.id:
        raise ValueError("A pattern needs an id")
    _REGISTRY[pattern.id] = pattern
    return pattern


def get_pattern(pattern_id: str) -> Pattern:
    try:
        return _REGISTRY[pattern_id]
    except KeyError:
        raise KeyError(f"Unknown pattern '{pattern_id}'") from None


def all_patterns() -> list[Pattern]:
    return list(_REGISTRY.values())


def load_svg_patterns(images_dir: str | Path) -> None:
    """
    Register one SvgPattern for every ``<images_dir>/<name>/source.svg``.

    Folders whose ``meta.json`` names another engine than "PathMaker" (the
    legacy spiral/lines folders) are skipped, those are built-in patterns now.
    """
    import json

    images_dir = Path(images_dir)
    if not images_dir.is_dir():
        return
    for folder in sorted(p for p in images_dir.iterdir() if p.is_dir()):
        svg = folder / "source.svg"
        if not svg.exists() or folder.name in _REGISTRY:
            continue
        meta = {}
        meta_file = folder / "meta.json"
        if meta_file.exists():
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
        if meta.get("engine", "PathMaker") != "PathMaker":
            continue
        register(SvgPattern(folder.name, svg, meta.get("label")))


register(SpiralPattern())
register(PolygonPattern())
register(RosePattern())
register(RandomLinesPattern())
