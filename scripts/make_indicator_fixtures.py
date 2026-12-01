"""Genera backend/tests/fixtures/indicators_reference.json con bibliotecas INDEPENDIENTES (WP-2).

    pip install TA-Lib ta        # solo para regenerar las fixtures (dependencias de desarrollo)
    python scripts/make_indicator_fixtures.py

Referencias:
- TA-Lib 0.8 (implementación en C, convenciones de Wilder con semilla SMA): SMA, EMA, RSI, MACDEXT, BBANDS, ATR.
- `ta` (pandas): VWAP móvil (TA-Lib no lo tiene).
Las fixtures se versionan; las pruebas comparan contra ellas sin necesitar estas bibliotecas.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "backend" / "tests" / "fixtures" / "indicators_reference.json"


def synthetic(n=300, seed=7):
    rng = np.random.default_rng(seed)
    close = 100 * np.exp(np.cumsum(rng.normal(0.0005, 0.02, n)))
    open_ = close * (1 + rng.normal(0, 0.004, n))
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.006, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.006, n)))
    volume = rng.uniform(100, 1000, n)
    return open_, high, low, close, volume


def clean(a):
    return [None if (v is None or np.isnan(v)) else float(v) for v in np.asarray(a, dtype=float)]


def main():
    import pandas as pd
    import talib
    from talib import MA_Type
    import ta

    o, h, l_, c, v = synthetic()
    m, s, hist = talib.MACDEXT(c, 12, MA_Type.EMA, 26, MA_Type.EMA, 9, MA_Type.EMA)
    # MACD estándar con EMA de TA-Lib: cada EMA desde el inicio de la serie (MACDEXT siembra la rápida más tarde).
    line = talib.EMA(c, 12) - talib.EMA(c, 26)
    sig = np.full(len(c), np.nan)
    sig[25:] = talib.EMA(line[25:], 9)
    up, mid, lo = talib.BBANDS(c, 20, 2.0, 2.0, MA_Type.SMA)
    vwap = ta.volume.VolumeWeightedAveragePrice(pd.Series(h), pd.Series(l_), pd.Series(c), pd.Series(v),
                                                window=20, fillna=False).volume_weighted_average_price()
    data = {
        "fuente": {"talib": talib.__version__, "ta": getattr(ta, "__version__", "desconocida"),
                   "serie": "sintética, numpy default_rng(seed=7), 300 velas"},
        "input": {"open": clean(o), "high": clean(h), "low": clean(l_), "close": clean(c), "volume": clean(v)},
        "sma20": clean(talib.SMA(c, 20)),
        "ema12": clean(talib.EMA(c, 12)),
        "rsi14": clean(talib.RSI(c, 14)),
        "macd": clean(line), "macd_signal": clean(sig), "macd_hist": clean(line - sig),
        "macdext": clean(m), "macdext_signal": clean(s),          # convención de TA-Lib (para la convergencia)
        "bb_upper": clean(up), "bb_middle": clean(mid), "bb_lower": clean(lo),
        "atr14": clean(talib.ATR(h, l_, c, 14)),
        "vwap20": clean(vwap.to_numpy()),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data), encoding="utf-8")
    print(f"Fixtures escritas en {OUT}")


if __name__ == "__main__":
    main()
