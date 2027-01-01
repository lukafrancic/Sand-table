"""
Turning a picture into a wiggly spiral: one line from the center outward that
zigzags strongly where the picture is dark and runs smooth where it is light.
"""
import io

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
    A spiral whose turns are close together where the picture is dark and far
    apart where it is light.

    Along every direction from the center the "number of lines" is added up
    from the local density (1 / spacing). The spiral's n-th turn then sits
    where that sum reaches n.

    :return: XY points in mm
    """
    step = 4.0                                      # mm along the line
    n = dark.shape[0] - 1
    rays = 720
    angle = np.linspace(0, 2 * np.pi, rays, endpoint=False)
    r = np.linspace(0, radius, int(radius) + 1)
    col = np.clip((np.outer(np.cos(angle), r) / radius + 1) / 2 * n, 0, n)
    row = np.clip((1 - np.outer(np.sin(angle), r) / radius) / 2 * n, 0, n)
    d = dark[row.round().astype(int), col.round().astype(int)]

    density = 1 / spacing_light + d * (1 / spacing_dark - 1 / spacing_light)
    count = np.zeros_like(density)
    count[:, 1:] = np.cumsum(
        (density[:, 1:] + density[:, :-1]) / 2 * np.diff(r), axis=1)

    theta, out = 0.0, []
    end = 2 * np.pi * count[:, -1].max()
    while theta < end:
        ray = int(round(theta / (2 * np.pi) * rays)) % rays
        radial = float(np.interp(theta / (2 * np.pi), count[ray], r))
        out.append((theta, radial))
        theta += min(0.3, step / max(radial, spacing_dark))
    theta, radial = np.array(out).T
    # finish with the rim, so the last turn closes
    rim = theta[-1] + np.linspace(0, 2 * np.pi, int(2 * np.pi * radius / step))
    theta = np.concatenate((theta, rim[1:]))
    radial = np.concatenate((radial, np.full(len(rim) - 1, radius)))
    return np.column_stack((radial * np.cos(theta), radial * np.sin(theta)))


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

