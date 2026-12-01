"""Estadística para la evaluación fuera de muestra: *block bootstrap* de series diarias (WP-9, WP-11B)."""
from __future__ import annotations

import numpy as np


def block_bootstrap_indices(n: int, block: int, rng) -> np.ndarray:
    """Índices de un remuestreo por bloques móviles de longitud `block` (conserva la autocorrelación corta)."""
    if n <= 0:
        return np.array([], dtype=int)
    block = max(1, min(block, n))
    starts = rng.integers(0, n - block + 1, size=int(np.ceil(n / block)))
    return np.concatenate([np.arange(s, s + block) for s in starts])[:n]


def bootstrap_totals(daily_returns, block: int = 10, n_boot: int = 2000, seed: int = 42) -> np.ndarray:
    """Rendimiento total (Σ rendimientos diarios) de cada remuestreo."""
    r = np.asarray(daily_returns, float)
    rng = np.random.default_rng(seed)
    return np.array([r[block_bootstrap_indices(len(r), block, rng)].sum() for _ in range(n_boot)])


def bootstrap_se_total(daily_returns, block: int = 10, n_boot: int = 2000, seed: int = 42) -> float:
    return float(np.std(bootstrap_totals(daily_returns, block, n_boot, seed), ddof=1)) if len(daily_returns) > 1 else 0.0


def daily_returns_from_equity(equity) -> np.ndarray:
    e = np.asarray(equity, float)
    return e[1:] / e[:-1] - 1 if len(e) > 1 else np.array([])
