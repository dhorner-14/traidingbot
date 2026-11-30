"""Indicadores técnicos puros (sin E/S), probados contra una referencia independiente (TA-Lib y `ta`).

Convenciones (documentadas en docs/INDICADORES.md):
- Las salidas tienen la MISMA longitud que la entrada; las posiciones sin historia suficiente valen NaN.
- Solo usan datos hasta cada índice (nada del futuro).
- Wilder exacto: el primer promedio es la SMA de los primeros n valores; después, (prev·(n−1) + x) / n.
- EMA: semilla = SMA de los primeros n valores; después, α = 2/(n+1).
- Bollinger usa desviación estándar POBLACIONAL (ddof = 0), igual que TA-Lib.
"""
from __future__ import annotations

import numpy as np


def _arr(x) -> np.ndarray:
    a = np.asarray(x, dtype=float)
    if a.ndim != 1:
        raise ValueError("se espera una serie unidimensional")
    return a


def _check_period(n: int):
    if int(n) != n or n < 1:
        raise ValueError(f"periodo inválido: {n}")


def sma(x, n: int) -> np.ndarray:
    x = _arr(x); _check_period(n)
    out = np.full(len(x), np.nan)
    if len(x) >= n:
        c = np.cumsum(np.insert(x, 0, 0.0))
        out[n - 1:] = (c[n:] - c[:-n]) / n
    return out


def _seeded_recursive(x: np.ndarray, n: int, alpha: float, start: int = 0) -> np.ndarray:
    """Promedio recursivo con semilla SMA de los primeros n valores válidos desde `start`."""
    out = np.full(len(x), np.nan)
    first = start + n - 1
    if len(x) <= first:
        return out
    out[first] = x[start:first + 1].mean()
    for i in range(first + 1, len(x)):
        out[i] = out[i - 1] + alpha * (x[i] - out[i - 1])
    return out


def ema(x, n: int) -> np.ndarray:
    x = _arr(x); _check_period(n)
    return _seeded_recursive(x, n, 2.0 / (n + 1))


def wilder(x, n: int, start: int = 0) -> np.ndarray:
    """Suavizado de Wilder (RMA): α = 1/n con semilla SMA."""
    x = _arr(x); _check_period(n)
    return _seeded_recursive(x, n, 1.0 / n, start)


def rsi_wilder(close, n: int = 14) -> np.ndarray:
    """RSI de Wilder. Casos límite: sin pérdidas → 100; sin ganancias ni pérdidas → 50 (mercado plano)."""
    c = _arr(close); _check_period(n)
    out = np.full(len(c), np.nan)
    if len(c) <= n:
        return out
    d = np.diff(c)
    gain = np.where(d > 0, d, 0.0)
    loss = np.where(d < 0, -d, 0.0)
    ag, al = wilder(gain, n), wilder(loss, n)           # índices de d: la primera media cae en d[n-1] = precio n
    with np.errstate(divide="ignore", invalid="ignore"):
        rs = ag / al
        r = 100.0 - 100.0 / (1.0 + rs)
    r = np.where((al == 0) & (ag > 0), 100.0, r)
    r = np.where((al == 0) & (ag == 0), 50.0, r)
    out[1:] = r
    return out


def macd(close, fast: int = 12, slow: int = 26, signal: int = 9) -> dict:
    """MACD = EMA(fast) − EMA(slow); señal = EMA(signal) de la línea MACD; histograma = MACD − señal."""
    c = _arr(close)
    if not fast < slow:
        raise ValueError("fast debe ser menor que slow")
    line = ema(c, fast) - ema(c, slow)
    sig = np.full(len(c), np.nan)
    start = slow - 1                                    # primer índice con línea MACD definida
    if len(c) > start:
        sig = _seeded_recursive(np.where(np.isnan(line), 0.0, line), signal, 2.0 / (signal + 1), start)
    return {"macd": line, "signal": sig, "hist": line - sig}


def bollinger(close, n: int = 20, k: float = 2.0) -> dict:
    c = _arr(close); _check_period(n)
    mid = sma(c, n)
    sd = np.full(len(c), np.nan)
    for i in range(n - 1, len(c)):
        sd[i] = c[i - n + 1:i + 1].std(ddof=0)
    return {"middle": mid, "upper": mid + k * sd, "lower": mid - k * sd,
            "bandwidth": np.where(mid != 0, (2 * k * sd) / mid, np.nan)}


def true_range(high, low, close) -> np.ndarray:
    h, l_, c = _arr(high), _arr(low), _arr(close)
    if not (len(h) == len(l_) == len(c)):
        raise ValueError("high, low y close deben tener la misma longitud")
    tr = np.full(len(c), np.nan)
    if len(c) > 1:
        prev = c[:-1]
        tr[1:] = np.maximum.reduce([h[1:] - l_[1:], np.abs(h[1:] - prev), np.abs(l_[1:] - prev)])
    return tr


def atr_wilder(high, low, close, n: int = 14) -> np.ndarray:
    """ATR de Wilder. El primer rango verdadero necesita el cierre anterior, así que empieza en el índice 1."""
    tr = true_range(high, low, close)
    _check_period(n)
    return wilder(np.where(np.isnan(tr), 0.0, tr), n, start=1)


def vwap_rolling(high, low, close, volume, n: int = 20) -> np.ndarray:
    """VWAP móvil de n velas con precio típico (H+L+C)/3 ponderado por volumen.

    Con velas diarias aproxima al VWAP de sesión (que en rigor es intradía). Si el volumen de la ventana es 0, NaN.
    """
    h, l_, c, v = _arr(high), _arr(low), _arr(close), _arr(volume)
    _check_period(n)
    if (v < 0).any():
        raise ValueError("volumen negativo")
    tp = (h + l_ + c) / 3.0
    pv, vv = sma(tp * v, n) * n, sma(v, n) * n
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(vv > 0, pv / vv, np.nan)


def last(x) -> float | None:
    """Último valor como float (None si es NaN): útil para la API y el LLM."""
    v = float(np.asarray(x)[-1]) if len(x) else float("nan")
    return None if np.isnan(v) else v
