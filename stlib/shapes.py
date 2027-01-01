"""
Pure geometry used by the patterns. Everything is in mm.

Many shapes are described by their *outline function* r(theta): how far the
edge is from the center at a given angle. That makes them easy to scale, turn
and blend into each other.
"""
import math

import numpy as np

GOLDEN_ANGLE = math.pi * (3 - math.sqrt(5))


# ---------------------------------------------------------------------------
# Lines
# ---------------------------------------------------------------------------
def densify(pts: np.ndarray, max_seg: float = 5.0) -> np.ndarray:
    """
    Split long segments of a polyline.

    The table moves in polar coordinates, so a straight line has to be given
    as many short pieces. Not shorter than needed: the Pi can only send about
    20 moves per second.
    """
    pts = np.asarray(pts, dtype=float)
    seg = np.diff(pts, axis=0)
    n = np.maximum(1, np.ceil(np.hypot(seg[:, 0], seg[:, 1]) / max_seg)
                   ).astype(int)
    idx = np.repeat(np.arange(len(seg)), n)
    step = np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n) + 1
    inner = pts[idx] + seg[idx] * (step / n[idx])[:, None]
    return np.vstack((pts[:1], inner))


# ---------------------------------------------------------------------------
# Outline functions, all with a maximum radius of 1
# ---------------------------------------------------------------------------
def circle(theta):
    return np.ones_like(theta)


def polygon(sides: int):
    def outline(theta):
        sector = 2 * np.pi / sides
        return np.cos(sector / 2) / np.cos(np.mod(theta, sector) - sector / 2)
    return outline


def star(points: int, inner: float):
    """Star with straight edges, ``inner`` is the inner/outer radius ratio."""
    def outline(theta):
        half = np.pi / points
        m = np.mod(theta, 2 * half)
        m = np.where(m > half, 2 * half - m, m)
        return inner * np.sin(half) / (np.sin(m) + inner * np.sin(half - m))
    return outline


def flower(petals: int = 6, depth: float = 0.25):
    return lambda theta: 1 - depth + depth * np.cos(petals * theta)


def superformula(m: int, n1: float, n23: float):
    """Gielis' superformula, normalised to a maximum of 1."""
    def raw(theta):
        a = np.abs(np.cos(m * theta / 4)) ** n23
        b = np.abs(np.sin(m * theta / 4)) ** n23
        return (a + b) ** (-1 / n1)

    top = raw(np.linspace(0, 2 * np.pi, 20001)).max()
    return lambda theta: raw(theta) / top


def angles(corners: int = 1, samples: int = 240) -> np.ndarray:
    """
    Angles of one clockwise turn. ``corners`` evenly spaced angles are always
    included, so sharp corners are not cut off.
    """
    turn = np.union1d(np.linspace(0, 1, samples + 1),
                      np.linspace(0, 1, corners + 1))
    return -2 * np.pi * turn


def nested(outlines, radii, turn_deg: float, theta: np.ndarray) -> np.ndarray:
    """
    One closed outline per radius, each turned a bit further (clockwise).

    :param outlines: outline function, or a list with one per radius
    """
    if callable(outlines):
        outlines = [outlines] * len(radii)
    pts = []
    for i, (outline, radius) in enumerate(zip(outlines, radii)):
        r = radius * outline(theta)
        a = theta - i * np.radians(turn_deg)
        pts.append(np.column_stack((r * np.cos(a), r * np.sin(a))))
    return np.vstack(pts)


# ---------------------------------------------------------------------------
# Spirograph
# ---------------------------------------------------------------------------
def hypotrochoid(ring: int, wheel: int, pen: float, radius: float):
    """
    The curve of a pen in a wheel rolling inside a ring.

    :param ring, wheel: teeth of the two gears, wheel < ring
    :param pen: pen position, 0 = wheel center, 1 = wheel rim
    :param radius: size of the finished figure
    """
    turns = wheel // math.gcd(ring, wheel)  # until the curve closes
    t = np.linspace(0, 2 * np.pi * turns, 720 * turns + 1)
    arm = ring - wheel
    d = pen * wheel
    ratio = arm / wheel
    pts = np.column_stack((arm * np.cos(t) + d * np.cos(ratio * t),
                           arm * np.sin(t) - d * np.sin(ratio * t)))
    return pts * radius / (arm + d)


# ---------------------------------------------------------------------------
# Phyllotaxis
# ---------------------------------------------------------------------------
def sunflower_circles(count: int, radius: float, spacing: float):
    """
    Circles placed like sunflower seeds, joined into one line. The next circle
    is always the closest unvisited one, which keeps the joints short.
    """
    i = np.arange(count) + 0.5
    rho = spacing * np.sqrt(i)
    centers = np.column_stack((rho * np.cos(i * GOLDEN_ANGLE),
                               rho * np.sin(i * GOLDEN_ANGLE)))
    step = 4 / radius                      # about 4 mm of arc per point

    last = np.array([0.0, 0.0])
    route = centers[_short_tour(centers)]
    pts = []
    for k, (cx, cy) in enumerate(route):
        # enter on the side facing where we come from, draw the full circle,
        # then carry on to the side facing the next one. This way the joints
        # only bridge the gaps and don't cut through the circles.
        start = math.atan2(last[1] - cy, last[0] - cx)
        sweep = 2 * math.pi
        if k + 1 < len(route):
            nx, ny = route[k + 1]
            leave = math.atan2(ny - cy, nx - cx)
            sweep += (start - leave) % (2 * math.pi)
        a = start - np.linspace(0, sweep, int(math.ceil(sweep / step)) + 1)
        loop = np.column_stack((cx + radius * np.cos(a),
                                cy + radius * np.sin(a)))
        pts.append(loop)
        last = loop[-1]
    return np.vstack(pts)


def _short_tour(pts: np.ndarray) -> list[int]:
    """
    A short route through all points starting at the first one: always go to
    the nearest neighbour, then untangle it (2-opt).
    """
    dist = np.hypot(*(pts[:, None] - pts[None]).T)
    order, todo = [0], list(range(1, len(pts)))
    while todo:
        order.append(todo.pop(int(dist[order[-1], todo].argmin())))

    order = np.array(order)
    n = len(order)
    for _ in range(30):
        improved = False
        for a in range(n - 2):
            # gain of reversing order[a+1 .. b] for every b
            b = np.arange(a + 2, n)
            i, j = order[a], order[a + 1]
            after = np.append(order[b[:-1] + 1], -1)
            change = dist[i, order[b]] - dist[i, j]
            change[:-1] += dist[j, after[:-1]] - dist[order[b[:-1]], after[:-1]]
            best = int(change.argmin())
            if change[best] < -1e-9:
                order[a + 1:b[best] + 1] = order[a + 1:b[best] + 1][::-1]
                improved = True
        if not improved:
            break
    return order.tolist()


# ---------------------------------------------------------------------------
# Maze
# ---------------------------------------------------------------------------
def maze_loop(width: float, radius: float, winding: float,
              rng: np.random.Generator) -> np.ndarray:
    """
    A random maze drawn as one closed line that never crosses itself.

    A random spanning tree is grown over a grid of cells inside the circle and
    the line walks around that tree. Neighbouring lines are ``width`` apart.

    :param winding: 0..1, high gives long winding corridors, low gives many
        short dead ends
    """
    size = 2 * width                       # grid cell of the tree
    reach = int(radius // size) + 1

    def inside(cell):
        x, y = (abs((c + 0.5) * size) + width / 2 for c in cell)
        return math.hypot(x, y) <= radius

    cells = {(i, j) for i in range(-reach, reach) for j in range(-reach, reach)
             if inside((i, j))}
    if not cells:
        raise ValueError("The corridors are too wide for this maze radius")

    # growing tree algorithm
    steps = ((1, 0), (-1, 0), (0, 1), (0, -1))
    start = min(cells, key=lambda c: (abs(c[0]) + abs(c[1]), c))
    links = {start: set()}
    active = [start]
    while active:
        k = (len(active) - 1 if rng.random() < winding
             else int(rng.integers(len(active))))
        x, y = active[k]
        free = [(x + dx, y + dy) for dx, dy in steps
                if (x + dx, y + dy) in cells and (x + dx, y + dy) not in links]
        if not free:
            active.pop(k)
            continue
        new = free[int(rng.integers(len(free)))]
        links[(x, y)].add(new)
        links[new] = {(x, y)}
        active.append(new)

    # Each cell has 2x2 path points. Points on a side of the cell are joined
    # along that side, unless the tree goes through it: then the line crosses
    # into the neighbour instead. Every point ends up with two neighbours.
    nodes: dict = {}

    def join(a, b):
        nodes.setdefault(a, set()).add(b)
        nodes.setdefault(b, set()).add(a)

    for (x, y), linked in links.items():
        x0, y0, x1, y1 = 2 * x, 2 * y, 2 * x + 1, 2 * y + 1
        for (dx, dy), a, b in (((1, 0), (x1, y0), (x1, y1)),
                               ((-1, 0), (x0, y0), (x0, y1)),
                               ((0, 1), (x0, y1), (x1, y1)),
                               ((0, -1), (x0, y0), (x1, y0))):
            if (x + dx, y + dy) in linked:
                join(a, (a[0] + dx, a[1] + dy))
                join(b, (b[0] + dx, b[1] + dy))
            else:
                join(a, b)

    # walk the loop
    first = max(nodes, key=lambda p: (math.hypot(p[0] + .5, p[1] + .5), p))
    path, prev, cur = [first], None, first
    while True:
        nxt = min(n for n in nodes[cur] if n != prev)
        if prev is None or nxt != first:
            path.append(nxt)
        if nxt == first:
            break
        prev, cur = cur, nxt
    loop = (np.array(path) + 0.5) * width
    # the ball usually comes from the center: begin there, so the way to the
    # start doesn't cut through the finished maze
    k = int(np.hypot(*loop.T).argmin())
    loop = np.roll(loop, -k, axis=0)
    return np.vstack((loop, loop[:1]))


# ---------------------------------------------------------------------------
# Perlin noise
# ---------------------------------------------------------------------------
_GRADIENTS = np.array([(1, 1, 0), (-1, 1, 0), (1, -1, 0), (-1, -1, 0),
                       (1, 0, 1), (-1, 0, 1), (1, 0, -1), (-1, 0, -1),
                       (0, 1, 1), (0, -1, 1), (0, 1, -1), (0, -1, -1)])


def perlin(x, y, z, rng_perm: np.ndarray) -> np.ndarray:
    """3D gradient noise, roughly -1..1. ``rng_perm`` is a permutation of 256."""
    p = np.concatenate((rng_perm, rng_perm))
    x, y, z = np.broadcast_arrays(x, y, z)
    cell = [np.floor(v).astype(int) for v in (x, y, z)]
    frac = [v - c for v, c in zip((x, y, z), cell)]
    xi, yi, zi = (c & 255 for c in cell)
    fx, fy, fz = frac
    u, v, w = (t * t * t * (t * (t * 6 - 15) + 10) for t in frac)

    def corner(dx, dy, dz):
        g = _GRADIENTS[p[p[p[xi + dx] + yi + dy] + zi + dz] % 12]
        return (g[..., 0] * (fx - dx) + g[..., 1] * (fy - dy)
                + g[..., 2] * (fz - dz))

    def lerp(a, b, t):
        return a + t * (b - a)

    return lerp(
        lerp(lerp(corner(0, 0, 0), corner(1, 0, 0), u),
             lerp(corner(0, 1, 0), corner(1, 1, 0), u), v),
        lerp(lerp(corner(0, 0, 1), corner(1, 0, 1), u),
             lerp(corner(0, 1, 1), corner(1, 1, 1), u), v), w)
