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

from PIL import Image

from . import image, shapes
from .load_svg import get_pts_from_svg
from .path_maker import PathMaker, SpiralAboutCenter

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
    # (other parameter, value): only shown while that parameter has the value
    when: tuple = ()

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
            "when": ({"name": self.when[0], "value": self.when[1]}
                     if self.when else None),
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
    source: str = "parametric"   # or "image", the tab on the page
    deletable: bool = False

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
            "source": self.source,
            "deletable": self.deletable,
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


SHAPES = ((3, "Triangle"), (4, "Square"), (5, "Pentagon"),
          (6, "Hexagon"), (7, "Heptagon"), (8, "Octagon"))


class PolygonPattern(Pattern):
    """Nested polygons that grow while they rotate."""
    id = "polygon"
    label = "Polygons"
    description = "Regular polygons, scaled and turned step by step."
    params = (
        Param("sides", "Shape", 4, 3, 8, choices=SHAPES),
        Param("r_start", "First radius", 28, 5, R_MAX_MM, 1, "mm"),
        Param("r_end", "Last radius", 249, 5, R_MAX_MM, 1, "mm"),
        Param("count", "Number of shapes", 45, 1, 100),
        Param("turn", "Turn per shape", 9, -45, 45, 1, "°"),
    )

    def build(self, values, seed=None):
        # one closed outline at angle 0, traversed clockwise
        outline = -np.linspace(0, 2 * np.pi, values["sides"] + 1)

        radii = np.linspace(values["r_start"], values["r_end"],
                            values["count"])
        pts = []
        for i, radius in enumerate(radii):
            theta = outline - i * np.radians(values["turn"])
            pts.append(radius * np.column_stack((np.cos(theta),
                                                 np.sin(theta))))

        # the edges have to be subdivided, otherwise the polar motion bends
        # them into arcs
        return PathMaker(np.vstack(pts), eps=1, rot_angle=0, num_iterations=1)


class CirclePattern(Pattern):
    """Circles whose center is offset from the center of the table."""
    id = "circle"
    label = "Circles"
    description = ("Off-center circles, scaled and turned around the table "
                   "center with every revolution.")
    params = (
        Param("offset", "Center offset", 75, 0, 200, 1, "mm"),
        Param("r_start", "First circle radius", 50, 5, R_MAX_MM, 1, "mm"),
        Param("r_end", "Last circle radius", 150, 5, R_MAX_MM, 1, "mm"),
        Param("count", "Revolutions", 20, 1, 100),
        Param("turn", "Angle offset per revolution", 18, -90, 90, 1, "°"),
    )
    POINTS = 180  # per revolution, dense enough for the polar motion

    def build(self, values, seed=None):
        offset = values["offset"]
        largest = max(values["r_start"], values["r_end"])
        if offset + largest > R_MAX_MM:
            raise ValueError(
                f"Center offset + circle radius must not exceed {R_MAX_MM} mm "
                f"(now {offset + largest})")

        outline = -np.linspace(0, 2 * np.pi, self.POINTS + 1)
        radii = np.linspace(values["r_start"], values["r_end"],
                            values["count"])
        pts = []
        for i, radius in enumerate(radii):
            # the circle's center moves around the table center, each circle
            # starts at its point farthest out
            direction = -i * np.radians(values["turn"])
            theta = outline + direction
            x = offset * np.cos(direction) + radius * np.cos(theta)
            y = offset * np.sin(direction) + radius * np.sin(theta)
            pts.append(np.column_stack((x, y)))

        return PathMaker(np.vstack(pts), eps=None, rot_angle=0,
                         num_iterations=1)


# ---------------------------------------------------------------------------
# Patterns built from outlines and lines
# ---------------------------------------------------------------------------
def _path(pts: np.ndarray) -> PathMaker:
    """PathMaker for an XY polyline, straight lines stay straight."""
    return PathMaker(shapes.densify(pts), eps=None, rot_angle=0,
                     num_iterations=1)


def _check_radius(reach: float, what: str) -> None:
    if reach > R_MAX_MM:
        raise ValueError(
            f"{what} must not exceed {R_MAX_MM} mm (now {reach:.0f})")


# parameters shared by the "nested outlines" patterns
def _nested_params(r_start=28, r_end=245, count=30, turn=6):
    return (
        Param("r_start", "First radius", r_start, 5, R_MAX_MM, 1, "mm"),
        Param("r_end", "Last radius", r_end, 5, R_MAX_MM, 1, "mm"),
        Param("count", "Number of shapes", count, 1, 80),
        Param("turn", "Turn per shape", turn, -45, 45, 1, "°"),
    )


def _radii(values):
    return np.linspace(values["r_start"], values["r_end"], values["count"])


class StarPattern(Pattern):
    id = "star"
    label = "Stars"
    description = "Star polygons, scaled and turned step by step."
    params = (
        Param("points", "Points", 5, 3, 12),
        Param("inner", "Inner radius", 45, 15, 90, 1, "%"),
    ) + _nested_params()

    def build(self, values, seed=None):
        n = values["points"]
        outline = shapes.star(n, values["inner"] / 100)
        return _path(shapes.nested(outline, _radii(values), values["turn"],
                                   shapes.angles(2 * n)))


# value -> (label, outline, number of corners)
MORPH_SHAPES = {
    0: ("Circle", shapes.circle, 1),
    **{n: (label, shapes.polygon(n), n) for n, label in SHAPES},
    9: ("Star", shapes.star(5, 0.45), 10),
    10: ("Flower", shapes.flower(6), 6),
}
_MORPH_CHOICES = tuple((k, v[0]) for k, v in MORPH_SHAPES.items())


class MorphPattern(Pattern):
    id = "morph"
    label = "Morph"
    description = ("Outlines that slowly change from the first shape into "
                   "the last one.")
    params = (
        Param("first", "Inner shape", 4, 0, 10, choices=_MORPH_CHOICES),
        Param("last", "Outer shape", 0, 0, 10, choices=_MORPH_CHOICES),
    ) + _nested_params(count=35, turn=3)

    def build(self, values, seed=None):
        _, first, n_first = MORPH_SHAPES[values["first"]]
        _, last, n_last = MORPH_SHAPES[values["last"]]

        def blend(t):
            return lambda theta: (1 - t) * first(theta) + t * last(theta)

        count = values["count"]
        outlines = [blend(i / max(1, count - 1)) for i in range(count)]
        theta = shapes.angles(int(np.lcm(n_first, n_last)))
        return _path(shapes.nested(outlines, _radii(values), values["turn"],
                                   theta))


class SuperformulaPattern(Pattern):
    id = "superformula"
    label = "Superformula"
    description = "One formula for starfish, blobs and rounded polygons."
    params = (
        Param("m", "Symmetry", 5, 1, 16),
        Param("n1", "Fullness", 2, 0.3, 10, 0.1, kind="float"),
        Param("n23", "Sharpness", 7, 0.3, 12, 0.1, kind="float"),
    ) + _nested_params()

    def build(self, values, seed=None):
        m = values["m"]
        outline = shapes.superformula(m, values["n1"], values["n23"])
        return _path(shapes.nested(outline, _radii(values), values["turn"],
                                   shapes.angles(2 * m, 360)))


class SpirographPattern(Pattern):
    id = "spirograph"
    label = "Spirograph"
    description = "A pen in a toothed wheel rolling inside a ring."
    params = (
        Param("ring", "Ring teeth", 96, 20, 150),
        Param("wheel", "Wheel teeth", 36, 5, 100),
        Param("pen", "Pen offset", 80, 0, 150, 1, "%"),
        Param("radius", "Size", 230, 30, R_MAX_MM, 5, "mm"),
    )

    def build(self, values, seed=None):
        if values["wheel"] >= values["ring"]:
            raise ValueError("The wheel must have fewer teeth than the ring")
        return _path(shapes.hypotrochoid(
            values["ring"], values["wheel"], values["pen"] / 100,
            values["radius"]))


class WavyRingsPattern(Pattern):
    id = "wavy"
    label = "Wavy rings"
    description = "Rippled rings, the ripples twist from ring to ring."
    params = (
        Param("waves", "Waves around", 8, 1, 30),
        Param("height", "Wave height", 10, 0, 50, 1, "mm"),
        Param("r_start", "Inner radius", 30, 0, R_MAX_MM, 1, "mm"),
        Param("r_end", "Outer radius", 230, 10, R_MAX_MM, 1, "mm"),
        Param("count", "Number of rings", 25, 1, 60),
        Param("twist", "Twist per ring", 20, -180, 180, 1, "°"),
    )

    def build(self, values, seed=None):
        height, waves = values["height"], values["waves"]
        _check_radius(max(values["r_start"], values["r_end"]) + height,
                      "Radius + wave height")
        theta = shapes.angles(2 * waves, 360)
        pts = []
        for i, base in enumerate(_radii(values)):
            # flatten the ripples near the center so they don't flip over
            amp = min(height, base)
            r = base + amp * np.sin(waves * theta
                                    + i * np.radians(values["twist"]))
            pts.append(np.column_stack((r * np.cos(theta),
                                        r * np.sin(theta))))
        return _path(np.vstack(pts))


class PerlinRingsPattern(Pattern):
    id = "perlin"
    label = "Noise rings"
    description = "Rings shaped by Perlin noise, like contour lines on a map."
    randomized = True
    params = (
        Param("count", "Number of rings", 30, 2, 60),
        Param("r_start", "Inner radius", 20, 0, R_MAX_MM, 1, "mm"),
        Param("r_end", "Outer radius", 210, 10, R_MAX_MM, 1, "mm"),
        Param("height", "Wave height", 35, 0, 80, 1, "mm"),
        Param("detail", "Waves around", 1.5, 0.5, 6, 0.1, kind="float"),
        Param("change", "Change per ring", 7, 0, 40, 1, "%"),
    )

    def build(self, values, seed=None):
        height, detail = values["height"], values["detail"]
        _check_radius(max(values["r_start"], values["r_end"]) + height,
                      "Radius + wave height")
        rng = np.random.default_rng(seed)
        perm = rng.permutation(256)
        shift = rng.uniform(0, 256, 3)
        theta = shapes.angles(samples=300)
        pts = []
        for i, base in enumerate(_radii(values)):
            # sampling the noise along a circle makes each ring close
            noise = shapes.perlin(detail * np.cos(theta) + shift[0],
                                  detail * np.sin(theta) + shift[1],
                                  i * values["change"] / 100 + shift[2], perm)
            r = base + min(height, base) * np.clip(noise * 1.3, -1, 1)
            pts.append(np.column_stack((r * np.cos(theta),
                                        r * np.sin(theta))))
        return _path(np.vstack(pts))


class PhyllotaxisPattern(Pattern):
    id = "phyllotaxis"
    label = "Sunflower"
    description = "Small circles arranged like the seeds of a sunflower."
    params = (
        Param("count", "Number of circles", 80, 2, 200),
        Param("size", "Circle radius", 18, 4, 60, 1, "mm"),
        Param("spacing", "Spacing", 24, 5, 60, 1, "mm"),
    )

    def build(self, values, seed=None):
        _check_radius(values["spacing"] * np.sqrt(values["count"] - 0.5)
                      + values["size"], "Outermost circle")
        return _path(shapes.sunflower_circles(
            values["count"], values["size"], values["spacing"]))


class MazePattern(Pattern):
    id = "maze"
    label = "Maze"
    description = "A random maze made of one line that never crosses itself."
    randomized = True
    params = (
        Param("width", "Line spacing", 16, 8, 40, 1, "mm"),
        Param("radius", "Maze radius", 240, 60, R_MAX_MM, 5, "mm"),
        Param("winding", "Long corridors", 70, 0, 100, 5, "%"),
    )

    def build(self, values, seed=None):
        return _path(shapes.maze_loop(
            values["width"], values["radius"], values["winding"] / 100,
            np.random.default_rng(seed)))


class EraserPattern(Pattern):
    id = "eraser"
    label = "Eraser"
    description = "A tight spiral over the whole table to smooth the sand."
    params = (
        Param("spacing", "Line spacing", 7, 3, 30, 1, "mm"),
        Param("direction", "Direction", 0, 0, 1,
              choices=((0, "Center to edge"), (1, "Edge to center"))),
    )

    def build(self, values, seed=None):
        turns = R_MAX_MM / values["spacing"]
        n = int(turns * 180) + 1
        # spiral to the edge, then one full circle to finish the border
        theta = np.concatenate((np.linspace(0, 2 * np.pi * turns, n),
                                2 * np.pi * (turns + np.linspace(0, 1, 181)[1:])))
        r = np.minimum(theta / (2 * np.pi) * values["spacing"], R_MAX_MM)
        if values["direction"]:
            r, theta = r[::-1], theta[::-1]
        return _path(np.column_stack((r * np.cos(theta), r * np.sin(theta))))


class ImagePattern(Pattern):
    id = "photo"
    label = "Photo"
    description = ("Your picture as one spiral: dark areas get closer lines, "
                   "stronger wiggles, tighter folds or hatching. Bold shapes work "
                   "best.")
    source = "photo"
    upload = True
    params = (
        Param("style", "Style", 0, 0, 3,
              choices=((0, "Wiggle"), (1, "Line spacing"),
                       (2, "Adaptive fill"), (3, "Hatching"))),
        Param("zoom", "Zoom", 1, 0.5, 4, 0.05, kind="float"),
        Param("shift_x", "Move view right", 0, -100, 100, 1, "%"),
        Param("shift_y", "Move view up", 0, -100, 100, 1, "%"),
        Param("smoothing", "Smoothing filter", 2, 0, 2,
              choices=image.SMOOTHING),
        Param("strength", "Smoothing strength", 4, 0, 15, 0.5, "mm",
              kind="float"),
        Param("edges", "Bilateral edge tolerance", 12, 2, 50, 1, "%"),
        Param("contrast", "Contrast", 1.0, 0.5, 4, 0.1, kind="float"),
        Param("invert", "Tones", 0, 0, 1,
              choices=((0, "Dark = wiggly"), (1, "Light = wiggly"))),
        Param("radius", "Picture radius", 240, 80, R_MAX_MM - 10, 5, "mm"),
        Param("spacing_dark", "Spacing in dark areas", 4, 1, 15, 0.25, "mm",
              kind="float", when=("style", 1)),
        Param("spacing_light", "Spacing in light areas", 10, 1, 15, 0.5, "mm",
              kind="float", when=("style", 1)),
        Param("fill_dark", "Fold size in dark areas", 4, 1, 15, 0.5, "mm",
              kind="float", when=("style", 2)),
        Param("fill_light", "Fold size in light areas", 16, 4, 20, 1, "mm",
              kind="float", when=("style", 2)),
        Param("levels", "Brightness regions", 5, 3, 8, when=("style", 3)),
        Param("hatch_dark", "Hatch spacing in darkest", 4, 1, 20, 0.5, "mm",
              kind="float", when=("style", 3)),
        Param("hatch_light", "Hatch spacing in lightest", 12, 4, 20, 1, "mm",
              kind="float", when=("style", 3)),
        Param("spacing", "Line spacing", 15, 1, 20, 0.5, "mm", kind="float",
              when=("style", 0)),
        Param("height", "Wiggle height", 80, 10, 150, 5, "% of spacing",
              when=("style", 0)),
        Param("wavelength", "Wiggle length", 14, 2, 25, 0.5, "mm",
              kind="float", when=("style", 0)),
    )

    def __init__(self, image_file: Path | None = None):
        # set by the web server, without a file a demo picture is used
        self.image_file = image_file

    def darkness(self, values: dict) -> np.ndarray:
        """The picture as the spiral sees it."""
        if self.image_file and Path(self.image_file).exists():
            with Image.open(self.image_file) as f:
                img = f.convert("L")
        else:
            img = image.demo_image()
        img = image.frame(img, values["zoom"], values["shift_x"] / 100,
                          values["shift_y"] / 100)
        px_per_mm = (image.SIZE - 1) / (2 * values["radius"])
        return image.process(
            img, values["smoothing"], values["strength"] * px_per_mm,
            values["edges"] / 100, values["contrast"], bool(values["invert"]))

    def build(self, values, seed=None):
        if values["style"] == 1:
            if values["spacing_dark"] >= values["spacing_light"]:
                raise ValueError("The spacing in dark areas must be smaller "
                                 "than in light areas")
            return _path(image.spaced_spiral(
                self.darkness(values), values["radius"],
                values["spacing_dark"], values["spacing_light"]))
        if values["style"] == 2:
            if values["fill_dark"] >= values["fill_light"]:
                raise ValueError("The fold size in dark areas must be smaller "
                                 "than in light areas")
            return _path(image.adaptive_fill(
                self.darkness(values), values["radius"],
                values["fill_dark"], values["fill_light"]))
        if values["style"] == 3:
            if values["hatch_dark"] >= values["hatch_light"]:
                raise ValueError("The hatch spacing of the darkest region must "
                                 "be smaller than of the lightest")
            return _path(image.hatch(
                self.darkness(values), values["radius"], int(values["levels"]),
                values["hatch_dark"], values["hatch_light"]))
        height = values["spacing"] * values["height"] / 100
        _check_radius(values["radius"] + height / 2, "Radius + wiggle")
        pts = image.wiggle_spiral(self.darkness(values), values["radius"],
                                  values["spacing"], height,
                                  values["wavelength"])
        return _path(pts)

    def to_dict(self):
        return {**super().to_dict(), "upload": True}


class SvgPattern(Pattern):
    """A drawing from an svg file with a path labelled ``img_path``."""
    source = "image"
    params = (
        Param("count", "Repeats", 1, 1, 200),
        Param("first", "First size", 100, 10, 100, 1, "%"),
        Param("last", "Last size", 100, 10, 100, 1, "%"),
        Param("turn", "Turn per repeat", 10, -180, 180, 1, "°"),
    )

    def __init__(self, id: str, svg_file: Path):
        self.id = id
        self.label = id.replace("_", " ").title()
        self.description = "Drawing from an SVG file."
        self.svg_file = Path(svg_file)

    def points(self) -> np.ndarray:
        pts = np.array(get_pts_from_svg(str(self.svg_file)), dtype=float)
        if pts.size == 0:
            raise ValueError(f"No usable path found in {self.svg_file.name}")
        return pts

    def build(self, values, seed=None):
        """Repeat the drawing, scaling and turning each copy."""
        pts = self.points()
        sizes = np.linspace(values["first"], values["last"],
                            values["count"]) / 100
        length = np.hypot(*np.diff(pts, axis=0).T).sum()
        if length * sizes.sum() > 500_000:  # mm
            raise ValueError("This drawing is too long for that many repeats")
        copies = []
        for i, size in enumerate(sizes):
            a = -i * np.radians(values["turn"])
            rot = np.array([[np.cos(a), -np.sin(a)], [np.sin(a), np.cos(a)]])
            copies.append(size * pts @ rot.T)
        return _path(np.vstack(copies))


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------
_REGISTRY: dict[str, Pattern] = {}


def register(pattern: Pattern) -> Pattern:
    if not pattern.id:
        raise ValueError("A pattern needs an id")
    _REGISTRY[pattern.id] = pattern
    return pattern


def unregister(pattern_id: str) -> None:
    _REGISTRY.pop(pattern_id, None)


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
    The folder name is the name shown on the page.
    """
    images_dir = Path(images_dir)
    if not images_dir.is_dir():
        return
    for folder in sorted(p for p in images_dir.iterdir() if p.is_dir()):
        svg = folder / "source.svg"
        if svg.exists() and folder.name not in _REGISTRY:
            register(SvgPattern(folder.name, svg))


for _pattern in (SpiralPattern, PolygonPattern, CirclePattern, StarPattern,
                 MorphPattern, SuperformulaPattern, SpirographPattern,
                 RosePattern, WavyRingsPattern, PerlinRingsPattern,
                 PhyllotaxisPattern, MazePattern, EraserPattern,
                 ImagePattern):
    register(_pattern())
