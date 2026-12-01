"""WP-2: indicadores contra referencias independientes (TA-Lib, `ta`) con tolerancia 1e-6, y casos límite."""
import json
from pathlib import Path

import numpy as np
import pytest

from app import indicators as I

REF = json.loads((Path(__file__).parent / "fixtures" / "indicators_reference.json").read_text(encoding="utf-8"))
IN = {k: np.array(v, dtype=float) for k, v in REF["input"].items()}
H, L, C, V = IN["high"], IN["low"], IN["close"], IN["volume"]
TOL = 1e-6


def ref(name):
    return np.array([np.nan if x is None else x for x in REF[name]], dtype=float)


def same(mine, expected, tol=TOL):
    """Mismas posiciones sin definir (NaN) y mismos valores donde ambos están definidos."""
    assert np.array_equal(np.isnan(mine), np.isnan(expected)), "difieren las posiciones sin historia suficiente"
    ok = ~np.isnan(expected)
    assert np.max(np.abs(mine[ok] - expected[ok])) < tol


@pytest.mark.parametrize("name,fn", [
    ("sma20", lambda: I.sma(C, 20)),
    ("ema12", lambda: I.ema(C, 12)),
    ("rsi14", lambda: I.rsi_wilder(C, 14)),
    ("macd", lambda: I.macd(C)["macd"]),
    ("macd_signal", lambda: I.macd(C)["signal"]),
    ("macd_hist", lambda: I.macd(C)["hist"]),
    ("bb_upper", lambda: I.bollinger(C, 20, 2)["upper"]),
    ("bb_middle", lambda: I.bollinger(C, 20, 2)["middle"]),
    ("bb_lower", lambda: I.bollinger(C, 20, 2)["lower"]),
    ("atr14", lambda: I.atr_wilder(H, L, C, 14)),
    ("vwap20", lambda: I.vwap_rolling(H, L, C, V, 20)),
])
def test_matches_independent_reference(name, fn):
    same(fn(), ref(name))


def test_macd_converges_to_talib_macdext_after_warmup():
    """MACDEXT de TA-Lib siembra la EMA rápida en el índice 25; la definición estándar, en el 11.
    La diferencia es solo de semilla y desaparece: desde la vela 150 coinciden a 1e-6."""
    m = I.macd(C)
    assert np.max(np.abs(m["macd"][150:] - ref("macdext")[150:])) < TOL
    assert np.max(np.abs(m["signal"][150:] - ref("macdext_signal")[150:])) < TOL


def test_rsi_edge_cases():
    up = np.arange(1, 40, dtype=float)
    assert I.rsi_wilder(up, 14)[-1] == 100.0                     # sin pérdidas
    assert I.rsi_wilder(np.full(40, 5.0), 14)[-1] == 50.0        # sin ganancias ni pérdidas: plano = 50
    assert I.rsi_wilder(up[::-1], 14)[-1] == pytest.approx(0.0)  # sin ganancias
    assert np.isnan(I.rsi_wilder(up[:14], 14)).all()             # menos de n+1 precios


def test_degenerate_inputs():
    with pytest.raises(ValueError):
        I.sma(C, 0)
    with pytest.raises(ValueError):
        I.macd(C, fast=26, slow=12)
    with pytest.raises(ValueError):
        I.vwap_rolling(H, L, C, -V, 20)
    assert np.isnan(I.vwap_rolling(H, L, C, np.zeros_like(V), 20)).all()          # sin volumen: no definido
    assert np.isnan(I.ema(C[:5], 12)).all() and I.last(I.ema(C[:5], 12)) is None
    flat = I.bollinger(np.full(30, 7.0), 20)
    assert flat["upper"][-1] == flat["lower"][-1] == 7.0                            # sin volatilidad: bandas juntas


@pytest.mark.parametrize("fn", [
    lambda c, h, l, v: I.sma(c, 20), lambda c, h, l, v: I.ema(c, 12), lambda c, h, l, v: I.rsi_wilder(c),
    lambda c, h, l, v: I.macd(c)["signal"], lambda c, h, l, v: I.bollinger(c)["upper"],
    lambda c, h, l, v: I.atr_wilder(h, l, c), lambda c, h, l, v: I.vwap_rolling(h, l, c, v),
])
def test_no_future_data(fn):
    """Cambiar todo lo posterior a la vela t no cambia el valor en t."""
    t = 200
    base = fn(C, H, L, V)[t]
    rng = np.random.default_rng(1)
    k = rng.uniform(0.5, 2.0, len(C) - t - 1)
    C2, H2, L2, V2 = C.copy(), H.copy(), L.copy(), V.copy()
    C2[t + 1:] *= k; H2[t + 1:] *= k * 1.01; L2[t + 1:] *= k * 0.99; V2[t + 1:] *= 3
    assert fn(C2, H2, L2, V2)[t] == pytest.approx(base, abs=1e-12)
