"""
Helpers to turn the table's native motion commands back into XY geometry.

The Arduino receives moves as ``(r, dphi)``: r is an absolute radial position
in steps, dphi is a *relative* rotation in steps. Both axes travel linearly in
step space, so a single move is generally a curve in XY.
"""
import math

import numpy as np

RADIUS_STEPS_MM = 81.82     # steps per mm for the radial axis
ANGLE_STEPS_RAD = 4169.86   # steps per radian of rotation
MAX_SPEED_STEPS = 1000      # steps per second at 100 % speed


def moves_to_xy(moves, start_r_steps: float = 0.0, start_phi_steps: float = 0.0,
                max_dphi: float = 0.04, max_dr_mm: float = 2.0,
                max_points: int | None = None) -> np.ndarray:
    """
    Convert a list of ``(r, dphi)`` moves to an XY polyline in mm.

    Every move is subdivided so that curved moves (a long rotation with a
    changing radius, like a spiral) are drawn smoothly.

    :param moves: array-like of shape [N, 2] in steps
    :param max_dphi: max rotation per sub-segment in rad
    :param max_dr_mm: max radial travel per sub-segment in mm
    :param max_points: if given the result is evenly thinned to this size

    :return: array of shape [M, 2] in mm
    """
    moves = np.asarray(moves, dtype=float).reshape(-1, 2)

    r_new = moves[:, 0]
    dphi = moves[:, 1]
    r_old = np.concatenate(([start_r_steps], r_new[:-1]))
    phi_old = start_phi_steps + np.concatenate(([0.0], np.cumsum(dphi)[:-1]))

    # sub-segments per move
    n = np.maximum(
        np.ceil(np.abs(dphi) / ANGLE_STEPS_RAD / max_dphi),
        np.ceil(np.abs(r_new - r_old) / RADIUS_STEPS_MM / max_dr_mm))
    n = np.maximum(n, 1).astype(int)
    idx = np.repeat(np.arange(len(moves)), n)
    t = (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n) + 1) / n[idx]

    r = np.concatenate((
        [start_r_steps], r_old[idx] + (r_new - r_old)[idx] * t
    )) / RADIUS_STEPS_MM
    phi = np.concatenate((
        [start_phi_steps], phi_old[idx] + dphi[idx] * t
    )) / ANGLE_STEPS_RAD
    xy = np.column_stack((r * np.cos(phi), r * np.sin(phi)))

    if max_points and len(xy) > max_points:
        idx = np.linspace(0, len(xy) - 1, max_points).round().astype(int)
        xy = xy[idx]
    return xy


def thin_polyline(xy: np.ndarray, min_dist: float = 2.0,
                  corner_deg: float = 20.0) -> np.ndarray:
    """
    Drop points closer than ``min_dist`` mm to the last kept one, but keep the
    corners (direction changes above ``corner_deg``) so shapes stay sharp.
    """
    if len(xy) < 3:
        return xy
    seg = np.diff(xy, axis=0)
    heading = np.arctan2(seg[:, 1], seg[:, 0])
    turn = np.abs((np.diff(heading) + np.pi) % (2 * np.pi) - np.pi)
    corner = np.concatenate(([True], turn > math.radians(corner_deg), [True]))

    keep = [0]
    last_x, last_y = xy[0]
    for i, (x, y) in enumerate(xy.tolist()[1:], start=1):
        dist = math.hypot(x - last_x, y - last_y)
        if dist >= min_dist or (corner[i] and dist > 0.2) or i == len(xy) - 1:
            keep.append(i)
            last_x, last_y = x, y
    return xy[keep]


def moves_duration(moves, start_r_steps: float = 0.0,
                   speed_steps: float = MAX_SPEED_STEPS) -> float:
    """Estimated time in seconds to run the moves at the given speed."""
    moves = np.asarray(moves, dtype=float).reshape(-1, 2)
    if len(moves) == 0:
        return 0.0
    r = np.concatenate(([start_r_steps], moves[:, 0]))
    dr = np.abs(np.diff(r))
    steps = np.maximum(dr, np.abs(moves[:, 1]))  # axes move simultaneously
    return float(steps.sum() / speed_steps)
