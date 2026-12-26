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

    r_cur = start_r_steps
    phi_cur = start_phi_steps
    r_chunks = [np.array([r_cur])]
    phi_chunks = [np.array([phi_cur])]

    for r_new, dphi in moves:
        dphi_rad = abs(dphi) / ANGLE_STEPS_RAD
        dr_mm = abs(r_new - r_cur) / RADIUS_STEPS_MM
        n = max(1, math.ceil(dphi_rad / max_dphi), math.ceil(dr_mm / max_dr_mm))
        t = np.linspace(0, 1, n + 1)[1:]
        r_chunks.append(r_cur + (r_new - r_cur) * t)
        phi_chunks.append(phi_cur + dphi * t)
        r_cur, phi_cur = r_new, phi_cur + dphi

    r = np.concatenate(r_chunks) / RADIUS_STEPS_MM
    phi = np.concatenate(phi_chunks) / ANGLE_STEPS_RAD
    xy = np.column_stack((r * np.cos(phi), r * np.sin(phi)))

    if max_points and len(xy) > max_points:
        idx = np.linspace(0, len(xy) - 1, max_points).round().astype(int)
        xy = xy[idx]
    return xy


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
