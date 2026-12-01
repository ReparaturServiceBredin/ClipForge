"""Glättung des Kamerapfads: Kalman-Filter (konstante Geschwindigkeit) + RTS-Smoother.

Da der ganze Clip vorab analysiert wird, nutzen wir den Rauch-Tung-Striebel-Smoother
(vorwärts + rückwärts) - das ergibt ruhige Kamerafahrten ohne Verzögerung.
"""
from __future__ import annotations

import numpy as np


def kalman_rts(times: np.ndarray, values: np.ndarray, process_var: float, meas_var: float) -> np.ndarray:
    """times/values gleich lang; NaN in values = keine Messung (nur Prädiktion)."""
    n = len(times)
    if n == 0:
        return values.copy()
    if n == 1 or np.all(np.isnan(values)):
        return np.where(np.isnan(values), np.nanmean(values) if not np.all(np.isnan(values)) else 0, values)
    first = values[~np.isnan(values)][0]
    x = np.array([first, 0.0])
    P = np.diag([meas_var, 1e3])
    H = np.array([[1.0, 0.0]])
    R = np.array([[meas_var]])
    xs_f = np.zeros((n, 2))
    Ps_f = np.zeros((n, 2, 2))
    xs_p = np.zeros((n, 2))
    Ps_p = np.zeros((n, 2, 2))
    Fs = np.zeros((n, 2, 2))
    prev_t = times[0]
    for k in range(n):
        dt = max(1e-3, times[k] - prev_t) if k else 1e-3
        prev_t = times[k]
        F = np.array([[1.0, dt], [0.0, 1.0]])
        q = process_var
        Q = q * np.array([[dt ** 4 / 4, dt ** 3 / 2], [dt ** 3 / 2, dt ** 2]])
        x = F @ x
        P = F @ P @ F.T + Q
        xs_p[k], Ps_p[k], Fs[k] = x, P, F
        z = values[k]
        if not np.isnan(z):
            y = z - (H @ x)[0]
            S = (H @ P @ H.T + R)[0, 0]
            K = (P @ H.T)[:, 0] / S
            x = x + K * y
            P = (np.eye(2) - np.outer(K, H[0])) @ P
        xs_f[k], Ps_f[k] = x, P
    xs = xs_f.copy()
    for k in range(n - 2, -1, -1):
        Pp = Ps_p[k + 1]
        try:
            C = Ps_f[k] @ Fs[k + 1].T @ np.linalg.inv(Pp)
        except np.linalg.LinAlgError:
            continue
        xs[k] = xs_f[k] + C @ (xs[k + 1] - xs_p[k + 1])
    return xs[:, 0]


def smooth_path(times: np.ndarray, values: np.ndarray, smoothing: float, scale: float) -> np.ndarray:
    """smoothing 0..1 (0 = folgt direkt, 1 = sehr ruhig); scale = Bildbreite in Pixeln."""
    meas_var = (0.02 * scale) ** 2
    # Prozessrauschen: wie stark sich die "Kamera" beschleunigen darf
    q = (scale * (0.6 - 0.57 * smoothing)) ** 2
    out = kalman_rts(times, values, q, meas_var)
    # Totzone: Mini-Bewegungen (< 1.5 % der Breite) eliminieren -> wirkt wie ein ruhiger Kameramann
    dead = 0.015 * scale * (0.5 + smoothing)
    held = out.copy()
    for i in range(1, len(held)):
        if abs(out[i] - held[i - 1]) < dead:
            held[i] = held[i - 1]
    # Totzone erzeugt Stufen -> nochmals leicht glätten
    if len(held) > 3:
        return kalman_rts(times, held, q * 4, meas_var * 0.25)
    return held
