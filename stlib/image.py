"""
Turning a picture into a wiggly spiral: one line from the center outward that
zigzags strongly where the picture is dark and runs smooth where it is light.
"""
import io

import heapq

import numpy as np
from PIL import Image, ImageFilter, ImageOps

SIZE = 240          # px of the square the spiral samples from
MAX_STORED = 800    # px, uploads are shrunk to this
SMOOTHING = ((0, "None"), (1, "Gaussian"), (2, "Bilateral (keeps edges)"))


def store_upload(data: bytes, path) -> None:
    """Check an uploaded file and save it as a small grayscale PNG."""
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img).convert("RGBA")
    except Exception as e:  # Pillow raises many different types
        raise ValueError(f"Not a readable image: {e}") from None
    # transparent areas count as white
    white = Image.new("RGBA", img.size, "white")
    img = Image.alpha_composite(white, img).convert("L")
    img.thumbnail((MAX_STORED, MAX_STORED))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG")


def demo_image() -> Image.Image:
    """Shown as long as nothing was uploaded: a crescent."""
    y, x = np.mgrid[-1:1:SIZE * 1j, -1:1:SIZE * 1j]
    moon = (np.hypot(x, y) < 0.75) & (np.hypot(x - 0.35, y + 0.2) > 0.6)
    return Image.fromarray(np.where(moon, 20, 235).astype(np.uint8))


def frame(img: Image.Image, zoom: float, shift_x: float,
          shift_y: float) -> Image.Image:
    """
    Cut out the square that ends up on the table.

    :param zoom: 1 = the shorter side of the picture fills the circle
    :param shift_x, shift_y: move the cut-out, -1..1 (right and up)
    """
    w, h = img.size
    side = min(w, h) / zoom
    cx = w / 2 + shift_x * w / 2
    cy = h / 2 - shift_y * h / 2
    # outside the picture is filled with its typical border tone
    a = np.asarray(img)
    fill = int(np.median(np.concatenate((a[0], a[-1], a[:, 0], a[:, -1]))))
    return img.transform(
        (SIZE, SIZE), Image.Transform.EXTENT,
        (cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2),
        Image.Resampling.BILINEAR, fillcolor=fill)


def bilateral(a: np.ndarray, sigma_px: float, sigma_tone: float) -> np.ndarray:
    """Blur that only mixes pixels of similar brightness (0..1 array)."""
    radius = max(1, int(round(2 * sigma_px)))
    padded = np.pad(a, radius, mode="edge")
    total = np.zeros_like(a)
    weights = np.zeros_like(a)
    h, w = a.shape
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            other = padded[radius + dy:radius + dy + h,
                           radius + dx:radius + dx + w]
            weight = (np.exp(-(dx * dx + dy * dy) / (2 * sigma_px ** 2))
                      * np.exp(-(other - a) ** 2 / (2 * sigma_tone ** 2)))
            total += weight * other
            weights += weight
    return total / weights


def process(img: Image.Image, smoothing: int, strength_px: float,
            edge_tone: float, contrast: float, invert: bool) -> np.ndarray:
    """
    :return: darkness per pixel, 0 = smooth line, 1 = full wiggle
    """
    if smoothing == 1 and strength_px > 0:
        img = img.filter(ImageFilter.GaussianBlur(strength_px))
    a = np.asarray(img, dtype=float) / 255
    if smoothing == 2 and strength_px > 0:
        a = bilateral(a, min(strength_px, 8), edge_tone)

    # stretch to the full range, judged inside the visible circle only
    y, x = np.mgrid[-1:1:SIZE * 1j, -1:1:SIZE * 1j]
    low, high = np.percentile(a[x * x + y * y <= 1], (2, 98))
    if high - low > 0.02:
        a = np.clip((a - low) / (high - low), 0, 1)
    if invert:
        a = 1 - a
    # contrast > 1 pushes light areas towards smooth and dark towards full
    dark = 1 - a
    return dark ** contrast / (dark ** contrast + (1 - dark) ** contrast)


def wiggle_spiral(dark: np.ndarray, radius: float, spacing: float,
                  height: float, wavelength: float) -> np.ndarray:
    """
    :param dark: square darkness map covering the circle
    :param height: largest wiggle, peak to peak, in mm
    :return: XY points in mm
    """
    step = max(1.0, wavelength / 6)      # mm along the spiral per point
    growth = spacing / (2 * np.pi)       # radius per radian
    theta = [0.0]
    end = radius / growth
    while theta[-1] < end:
        r = growth * theta[-1]
        theta.append(theta[-1] + step / max(r, spacing / 2))
    theta = np.array(theta)
    base = np.minimum(growth * theta, radius)

    n = dark.shape[0] - 1
    col = np.clip((base * np.cos(theta) / radius + 1) / 2 * n, 0, n)
    row = np.clip((1 - base * np.sin(theta) / radius) / 2 * n, 0, n)
    d = dark[row.round().astype(int), col.round().astype(int)]

    phase = np.arange(len(theta)) * step / wavelength * 2 * np.pi
    r = np.clip(base + d * height / 2 * np.sin(phase), 0, None)
    return np.column_stack((r * np.cos(theta), r * np.sin(theta)))


def spaced_spiral(dark: np.ndarray, radius: float, spacing_dark: float,
                  spacing_light: float) -> np.ndarray:
    """
    An evenly spaced spiral, with extra lines between its turns where the
    picture is dark. The line sweeps back and forth over such a stretch, so the
    turns outside of it stay where they are.

    A stretch needing an even number of lines traces its first line twice, so
    that it leaves on the spiral going forward.

    :return: XY points in mm
    """
    step = 4.0                                      # mm along the line
    n = dark.shape[0] - 1
    end = 2 * np.pi * radius / spacing_light        # angle reaching the rim
    theta = np.linspace(0, end, int(end * radius / step) + 2)
    base = theta * spacing_light / (2 * np.pi)

    # mean darkness of the band between this turn and the next
    r = np.minimum(base[:, None] + spacing_light * np.linspace(0.1, 0.9, 5),
                   radius)
    col = np.rint((r * np.cos(theta)[:, None] / radius + 1) / 2 * n)
    row = np.rint((1 - r * np.sin(theta)[:, None] / radius) / 2 * n)
    d = dark[row.astype(int), col.astype(int)].mean(axis=1)

    # number of lines in the band
    density = 1 / spacing_light + d * (1 / spacing_dark - 1 / spacing_light)
    count = np.maximum(np.rint(spacing_light * density), 1).astype(int)
    # ignore changes which last only a short way (median over about 20 mm)
    width = np.maximum(10 / np.maximum(base, 10) / (theta[1] - theta[0]), 1)
    count = np.array([
        int(np.median(count[max(i - int(w), 0):i + int(w) + 1]))
        for i, w in enumerate(width)])

    # stretches with the same count, none longer than part of a turn; the
    # odd length keeps the joins from lining up
    turn = (theta // (1.37 * np.pi)).astype(int)
    cuts = np.flatnonzero((np.diff(count) != 0) | (np.diff(turn) != 0)) + 1
    starts = np.concatenate(([0], cuts))
    stops = np.concatenate((cuts, [len(theta) - 1]))

    out = [np.zeros((1, 2))]
    for i, j in zip(starts, stops):
        lines = count[i]
        passes = list(range(lines - 1, -1, -1))
        if lines % 2 == 0:
            passes.insert(0, lines - 1)
        for k, line in enumerate(passes):
            radial = np.minimum(
                base[i:j + 1] + line * spacing_light / lines, radius)
            xy = np.column_stack((radial * np.cos(theta[i:j + 1]),
                                  radial * np.sin(theta[i:j + 1])))
            out.append(xy if k % 2 == 0 else xy[::-1])

    # finish with the rim
    rim = end + np.linspace(0, 2 * np.pi, int(2 * np.pi * radius / step))
    out.append(radius * np.column_stack((np.cos(rim), np.sin(rim))))
    return np.concatenate(out)


def adaptive_fill(dark: np.ndarray, radius: float, spacing_dark: float,
                  spacing_light: float) -> np.ndarray:
    """
    One line that folds tightly where the picture is dark and stays open where
    it is light: a Hilbert curve over squares that are split more often the
    darker they are. Sizes halve with every split, so the spacings are
    approximate.

    The line starts in the center of the table, which fixes the orientation.

    :return: XY points in mm
    """
    n = dark.shape[0] - 1

    def px(mm):
        return int(np.clip((mm / radius + 1) / 2 * n, 0, n))

    pts = [(0.0, 0.0)]

    # square with corner (x, y) and edge vectors (xi, xj), (yi, yj)
    def curve(x, y, xi, xj, yi, yj):
        size = abs(xi + xj)
        cx, cy = x + (xi + yi) / 2, y + (xj + yj) / 2
        nearest = np.hypot(max(abs(cx) - size / 2, 0),
                           max(abs(cy) - size / 2, 0))
        if nearest > radius:
            return
        patch = dark[px(-cy - size / 2):px(-cy + size / 2) + 1,
                     px(cx - size / 2):px(cx + size / 2) + 1]
        wanted = spacing_light * (spacing_dark / spacing_light) ** patch.mean()
        if size > wanted * 1.41:
            curve(x, y, yi / 2, yj / 2, xi / 2, xj / 2)
            curve(x + xi / 2, y + xj / 2, xi / 2, xj / 2, yi / 2, yj / 2)
            curve(x + (xi + yi) / 2, y + (xj + yj) / 2,
                  xi / 2, xj / 2, yi / 2, yj / 2)
            curve(x + xi / 2 + yi, y + xj / 2 + yj,
                  -yi / 2, -yj / 2, -xi / 2, -xj / 2)
        elif np.hypot(cx, cy) <= radius:
            pts.append((cx, cy))

    curve(-radius, -radius, 2 * radius, 0, 0, 2 * radius)
    return np.array(pts)


def regions(dark: np.ndarray, count: int) -> np.ndarray:
    """
    The picture as brightness regions: 0 (lightest, left flat) to count - 1.
    Small specks are merged into their surroundings.
    """
    level = np.minimum((dark * count).astype(np.uint8), count - 1)
    return np.array(Image.fromarray(level).filter(ImageFilter.ModeFilter(7)))


def _pieces(mask, angle, spacing_px):
    """Straight parts of parallel lines inside the mask. Holes split a line."""
    n = mask.shape[0]
    a = np.radians(angle)
    t = np.arange(-n / 2, n / 2, 0.5)
    out = []
    for offset in np.arange(-n / 2 + spacing_px / 2, n / 2, spacing_px):
        x = np.rint(n / 2 - offset * np.sin(a) + t * np.cos(a)).astype(int)
        y = np.rint(n / 2 + offset * np.cos(a) + t * np.sin(a)).astype(int)
        ok = (x >= 0) & (x < n) & (y >= 0) & (y < n)
        ok[ok] = mask[y[ok], x[ok]]
        # start and end index of every run inside the mask
        edges = np.flatnonzero(np.diff(np.concatenate(([0], ok, [0]))))
        for i, j in zip(edges[::2], edges[1::2] - 1):
            if j - i >= 6:                                  # skip crumbs
                out.append(((int(x[i]), int(y[i])), (int(x[j]), int(y[j]))))
    return out


def _route(start, targets, cost, n):
    """Cheapest pixel path from start to whichever target is reached first."""
    best = {start: 0.0}
    back = {}
    queue = [(0.0, start)]
    while queue:
        d, i = heapq.heappop(queue)
        if d > best[i]:
            continue
        if i in targets:
            path = [i]
            while i in back:
                i = back[i]
                path.append(i)
            return path[::-1]
        for step, length in ((1, 1), (-1, 1), (n, 1), (-n, 1),
                             (n + 1, 1.414), (n - 1, 1.414),
                             (-n + 1, 1.414), (-n - 1, 1.414)):
            j = i + step
            if not 0 <= j < len(cost) or cost[j] is None:
                continue
            nd = d + cost[j] * length
            if nd < best.get(j, 1e18):
                best[j], back[j] = nd, i
                heapq.heappush(queue, (nd, j))
    raise ValueError("Could not connect the hatching")


def hatch(dark: np.ndarray, radius: float, count: int, spacing_dark: float,
          spacing_light: float) -> np.ndarray:
    """
    Every brightness region gets its own hatch angle and spacing, joined into
    one line. Light regions are drawn first, so that the denser hatching of the
    darker ones covers the lines travelled before. The way to the next piece
    prefers outlines and places which get hatched later.

    The line starts in the center of the table, which fixes the orientation.

    :return: XY points in mm
    """
    n = dark.shape[0]
    level = regions(dark, count)
    yy, xx = np.mgrid[0:n, 0:n]
    inside = np.hypot(xx - (n - 1) / 2, yy - (n - 1) / 2) <= (n - 1) / 2 - 1
    level[~inside] = 0

    border = np.zeros((n, n), bool)
    border[:-1] |= level[:-1] != level[1:]
    border[:, :-1] |= level[:, :-1] != level[:, 1:]

    # pixels are numbered row by row from here on
    here = (n // 2) * n + n // 2
    line = [here]
    for lv in range(1, count):
        spacing = spacing_light * (spacing_dark / spacing_light) ** (
            (lv - 1) / (count - 2))
        todo = {}
        for a, b in _pieces(level == lv, (lv - 1) * 65 % 180,
                            spacing / (2 * radius / (n - 1))):
            a, b = a[1] * n + a[0], b[1] * n + b[0]
            todo.setdefault(a, []).append(b)
            todo.setdefault(b, []).append(a)
        if not todo:
            continue
        price = np.full((n, n), 30.0)       # finished and flat areas
        price[level > lv] = 3.0             # gets hatched over later
        price[level == lv] = 2.0
        price[border] = 1.0                 # looks like an outline
        cost = [c if ok else None for c, ok in
                zip(price.ravel().tolist(), inside.ravel().tolist())]
        while todo:
            path = _route(here, todo, cost, n)
            start = path[-1]
            end = todo[start].pop()
            todo[end].remove(start)
            for key in {start, end}:
                if not todo[key]:
                    del todo[key]
            line += path[1:] + [end]
            here = end

    row, col = np.divmod(np.array(line), n)
    xy = np.column_stack((col, -row)) * (2 * radius / (n - 1))
    xy += (-radius, radius)
    xy[0] = 0
    # drop points in the middle of straight stretches
    if len(xy) > 2:
        a, b = xy[1:-1] - xy[:-2], xy[2:] - xy[1:-1]
        turn = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) > 1e-6
        back = (a * b).sum(axis=1) < 0
        xy = xy[np.concatenate(([True], turn | back, [True]))]
    return xy

