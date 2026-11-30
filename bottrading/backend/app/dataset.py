"""Datos para los modelos (WP-8): limpieza documentada, variables solo con el pasado, etiquetas y walk-forward.

Todo es código puro y probado (`tests/test_dataset.py`); el notebook `notebooks/02_modelos.ipynb` y el script
`scripts/build_dataset.py` solo lo llaman y muestran los resultados.

Definiciones (docs/MODELO.md):
- Emisión t = vela diaria t ya cerrada. La decisión se toma al cierre de t y se ejecuta a la apertura de t+1.
- `y`  = C_{t+1}/C_t − 1 (objetivo del protocolo de la práctica, regresión).
- `tp_antes_que_sl` = 1 si una entrada larga a la apertura de t+1, con el SL/TP que calcula `execution.plan_entry`
  y gestionada con `execution.on_bar` (las MISMAS funciones que usa el bot), toca el TP antes que el SL dentro de
  `max_hold_days` velas; 0 si toca antes el SL o se cumple el tiempo máximo sin tocar ninguno.
  Sin velas futuras suficientes para resolverla → sin etiqueta (la fila se descarta, nunca se rellena).
- Separación: GAP_DIAS = max(LAGS, max_hold_days) días sin usar entre entrenamiento y prueba (y al final de TR y de
  VA), para que ni las ventanas de entrada ni el horizonte de la etiqueta se traslapen.
"""
from __future__ import annotations

import csv
import math
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import execution as X
from .config import StrategyConfig, SymbolRule
from .costs import CostModel
from .indicators import atr_wilder, bollinger, macd, rsi_wilder, sma
from .mexc import DAY_MS, Candle
from .paper import PaperBroker

LAGS = 20
LABEL_HISTORY = 120               # velas que ve plan_entry (las mismas que pide el agente: agent.MIN_HISTORY)


def gap_days(lags: int, max_hold_days: int) -> int:
    return max(lags, max_hold_days)


def day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).date().isoformat()


# ------------------------------------------------------------------------------------------------ limpieza
def read_raw(path: Path) -> list[dict]:
    with Path(path).open(encoding="utf-8") as fh:
        return [{k: float(v) if k not in ("open_time", "close_time") else int(float(v)) for k, v in r.items()}
                for r in csv.DictReader(fh)]


def cleaning_report(symbol: str, raw: list[dict], clean: list[Candle], outlier_z: float = 8.0) -> dict:
    """Problemas detectados en la serie cruda y qué se hizo con cada uno. No rellena huecos (política del WP-24)."""
    ots = [r["open_time"] for r in raw]
    dup = len(ots) - len(set(ots))
    disorder = sum(1 for a, b in zip(ots, ots[1:]) if b < a)
    vals = ("open", "high", "low", "close", "volume")
    nonfinite = sum(1 for r in raw if not all(math.isfinite(r[k]) for k in vals))
    nonpos = sum(1 for r in raw if min(r["open"], r["high"], r["low"], r["close"]) <= 0)
    bad_ohlc = sum(1 for r in raw if r["high"] < max(r["open"], r["close"]) or r["low"] > min(r["open"], r["close"])
                   or r["low"] > r["high"])
    zero_vol = sum(1 for r in raw if r["volume"] == 0)
    clean_ots = {c.open_time for c in clean}
    excluded = [r for r in raw if r["open_time"] not in clean_ots]
    s = sorted(clean_ots)
    gaps = [(day(a), day(b), round((b - a) / DAY_MS) - 1) for a, b in zip(s, s[1:]) if b - a > 1.5 * DAY_MS]
    hours = sorted({datetime.fromtimestamp(t / 1000, timezone.utc).hour for t in s})
    shift = next((day(b) for a, b in zip(s, s[1:])
                  if datetime.fromtimestamp(a / 1000, timezone.utc).hour != datetime.fromtimestamp(b / 1000, timezone.utc).hour), None)
    closes = np.array([c.close for c in clean])
    lr = np.diff(np.log(closes))
    med = np.median(lr)
    mad = 1.4826 * np.median(np.abs(lr - med))
    z = np.abs(lr - med) / mad if mad > 0 else np.zeros_like(lr)
    outliers = [(day(clean[i + 1].open_time), round(float(lr[i]) * 100, 2)) for i in np.where(z > outlier_z)[0]]
    return {
        "simbolo": symbol, "filas_crudas": len(raw), "duplicadas": dup, "desordenadas": disorder,
        "nulos_o_infinitos": nonfinite, "precio_no_positivo": nonpos, "ohlc_incoherente": bad_ohlc,
        "volumen_cero": zero_vol, "excluidas": len(excluded),
        "excluidas_detalle": [f"{day(r['open_time'])}: vela aún abierta al descargar" for r in excluded],
        "filas_limpias": len(clean), "desde": day(s[0]), "hasta": day(s[-1]),
        "huecos": len(gaps), "dias_faltantes": sum(g[2] for g in gaps),
        "huecos_detalle": [f"{a} → {b}: faltan {n} día(s)" for a, b, n in gaps],
        "horas_apertura_utc": hours, "cambio_hora_apertura": shift,
        "atipicos": len(outliers), "atipicos_detalle": [f"{d}: {r:+.2f} % (log)" for d, r in outliers],
    }


CLEANING_ACTIONS = {
    "duplicadas": "Se conserva la primera; el resto se elimina.",
    "desordenadas": "Se ordena por open_time.",
    "nulos_o_infinitos": "Fila eliminada.",
    "precio_no_positivo": "Fila eliminada.",
    "ohlc_incoherente": "Fila eliminada (high < max(open, close) o low > min(open, close)).",
    "volumen_cero": "Se conserva (es un dato real del exchange) y se cuenta.",
    "excluidas": "La última vela estaba abierta al descargar: se excluye (solo velas cerradas).",
    "huecos": "No se rellenan. Los dos huecos (1 día en BTC y ETH, marzo de 2019) son anteriores a TR y no afectan "
              "a ninguna ventana de los modelos.",
    "cambio_hora_apertura": "MEXC abría las velas a las 16:00 UTC hasta esa fecha y a las 00:00 UTC después; "
                            "no afecta a TR/VA/TE (empiezan en 2020).",
    "atipicos": "Se conservan y se marcan (|z robusto| > 8 sobre el log-rendimiento): son movimientos reales "
                "(caídas de 2020/2021, FTX); quitarlos haría el backtest optimista.",
}


# ------------------------------------------------------------------------------------------------ variables
FEATURES_TECH = ["dist_sma20", "dist_sma50", "vol20", "rsi14", "macd_hist_rel", "bb_pctb", "atr_rel", "vol_ratio20"]


def feature_names(lags: int = LAGS) -> list[str]:
    return [f"r_t-{k}" for k in range(lags - 1, -1, -1)] + FEATURES_TECH


def feature_matrix(candles: list[Candle], lags: int = LAGS) -> tuple[list[str], np.ndarray]:
    """Fila i = variables con la información hasta el cierre de la vela i (todos los indicadores son causales).
    Las filas sin historia suficiente quedan con NaN."""
    c = np.array([x.close for x in candles], float)
    h = np.array([x.high for x in candles], float)
    l_ = np.array([x.low for x in candles], float)
    v = np.array([x.volume for x in candles], float)
    n = len(c)
    r = np.full(n, np.nan)
    r[1:] = c[1:] / c[:-1] - 1
    cols = []
    for k in range(lags - 1, -1, -1):
        col = np.full(n, np.nan)
        col[k:] = r[: n - k] if k else r
        cols.append(col)
    vol20 = np.full(n, np.nan)
    for i in range(21, n + 1):
        vol20[i - 1] = np.std(r[i - 20:i], ddof=1)
    hist = macd(c)["hist"]
    bb = bollinger(c, 20, 2.0)
    up, lo = bb["upper"], bb["lower"]
    with np.errstate(invalid="ignore", divide="ignore"):
        cols += [c / sma(c, 20) - 1, c / sma(c, 50) - 1, vol20, rsi_wilder(c, 14), hist / c,
                 (c - lo) / (up - lo), atr_wilder(h, l_, c, 14) / c, v / sma(v, 20)]
    return feature_names(lags), np.column_stack(cols)


# ------------------------------------------------------------------------------------------------ etiquetas
@dataclass
class Label:
    y: float | None                 # C_{t+1}/C_t − 1
    tp_antes_que_sl: int | None     # 1 / 0 / None (sin resolver)
    resultado: str                  # take_profit | stop_loss | tiempo | sin_resolver | sin_plan
    barras: int | None              # velas hasta la salida
    ret_neto: float | None          # rendimiento neto de costos de esa operación (todo el capital de la prueba)


def label_at(candles: list[Candle], t: int, cfg: StrategyConfig, rule: SymbolRule, costs: CostModel) -> Label:
    """Simula hacia adelante, con el motor de órdenes del bot, una entrada larga decidida al cierre de la vela t."""
    n = len(candles)
    y = candles[t + 1].close / candles[t].close - 1 if t + 1 < n else None
    if t + 1 >= n:
        return Label(y, None, "sin_resolver", None, None)
    cfg = replace(cfg, entry_order_type="market")
    ref = candles[t + 1].open                            # apertura de t+1 (igual que la repetición del agente)
    now = candles[t].close_time + 60_000
    plan, _ = X.plan_entry(candles[max(0, t + 1 - LABEL_HISTORY): t + 1], ref, 1000.0, cfg, rule, costs, now)
    if plan is None:
        return Label(y, None, "sin_plan", None, None)
    broker = PaperBroker(1000.0, qty_step=rule.qty_step, min_notional=rule.min_notional, costs=costs)
    if broker.buy(ref, 1000.0, "market").status != "executed":
        return Label(y, None, "sin_plan", None, None)
    pos: dict = {k: None for k in X.POSITION_FIELDS}
    pos.update(sl_price=plan.sl_price, tp_price=plan.tp_price, entry_time=now, entry_atr=plan.atr, oco_id="oco",
               invalidation_price=plan.invalidation_price, entry_price=ref)
    orders = X.make_bracket("label", "-", "e", "oco", broker.qty, plan.sl_price, plan.tp_price, now)
    for k in range(1, cfg.max_hold_days + 1):
        if t + k >= n:
            return Label(y, None, "sin_resolver", None, None)
        bar = candles[t + k]
        out = X.on_bar(pos, orders, bar, broker, cfg, bar.close_time + 60_000)
        if out.exit_reason:
            return Label(y, int(out.exit_reason == "take_profit"), out.exit_reason, k, broker.cash / 1000.0 - 1)
    t_exit = t + cfg.max_hold_days
    ref_exit = candles[t_exit + 1].open if t_exit + 1 < n else candles[t_exit].close
    X.exit_now(pos, orders, broker, ref_exit, "tiempo", candles[t_exit].close_time + 60_000)
    return Label(y, 0, "tiempo", cfg.max_hold_days, broker.cash / 1000.0 - 1)


def labels(candles: list[Candle], cfg: StrategyConfig, rule: SymbolRule, costs: CostModel) -> list[Label]:
    return [label_at(candles, t, cfg, rule, costs) for t in range(len(candles))]


# ------------------------------------------------------------------------------------------------ walk-forward
@dataclass
class Fold:
    id: str
    train: tuple[int, int]          # [inicio, fin) en índices de filas
    purge: tuple[int, int]          # filas descartadas entre entrenamiento y prueba
    test: tuple[int, int]

    def idx(self, part: str) -> np.ndarray:
        a, b = getattr(self, part)
        return np.arange(a, b)


def expanding_folds(n_rows: int, n_folds: int = 4, gap: int = LAGS, first_train_frac: float = 0.4) -> list[Fold]:
    """Pliegues expansivos: el primero entrena con `first_train_frac` de las filas y el resto se divide en
    `n_folds` bloques de prueba consecutivos. Entre entrenamiento y prueba se descartan `gap` filas."""
    if n_folds < 3:
        raise ValueError("El WP-8 exige al menos 3 pliegues.")
    start = int(n_rows * first_train_frac)
    size = (n_rows - start) // n_folds
    folds = []
    for k in range(n_folds):
        t0 = start + k * size
        t1 = n_rows if k == n_folds - 1 else t0 + size
        folds.append(Fold(f"F{k + 1}", (0, t0 - gap), (t0 - gap, t0), (t0, t1)))
    return folds


def overlap_violations(emission_ms: np.ndarray, train_idx: np.ndarray, test_idx: np.ndarray, lags: int,
                       max_hold: int) -> list[str]:
    """Verificación automática de no traslape entre un entrenamiento y su prueba:
    - el horizonte de la etiqueta de la última fila de entrenamiento termina antes de la primera emisión de prueba;
    - la ventana de entrada (lags velas) de la primera fila de prueba empieza después de la última emisión de
      entrenamiento."""
    out = []
    if len(train_idx) == 0 or len(test_idx) == 0:
        return ["entrenamiento o prueba vacíos"]
    tr_end, te_start = emission_ms[train_idx].max(), emission_ms[test_idx].min()
    if not tr_end < te_start:
        out.append("max(entrenamiento) ≥ min(prueba)")
    if not tr_end + max_hold * DAY_MS < te_start:
        out.append(f"el horizonte de la etiqueta ({max_hold} días) del entrenamiento alcanza la prueba")
    if not te_start - (lags - 1) * DAY_MS > tr_end:
        out.append(f"la ventana de {lags} rezagos de la prueba incluye emisiones de entrenamiento")
    return out


def purge_tail(emission_ms: np.ndarray, idx: np.ndarray, next_start_ms: int, gap: int) -> np.ndarray:
    """Quita del final de un conjunto las filas a menos de `gap` días del inicio del conjunto siguiente."""
    return idx[emission_ms[idx] < next_start_ms - gap * DAY_MS + 1]


def fit_scaler_in_fold(X_all: np.ndarray, fold: Fold):
    """Escalador reajustado en CADA pliegue solo con su entrenamiento. Devuelve (escalador, X_ent, X_prueba)."""
    from sklearn.preprocessing import StandardScaler
    tr, te = X_all[fold.idx("train")], X_all[fold.idx("test")]
    sc = StandardScaler().fit(tr)
    return sc, sc.transform(tr), sc.transform(te)
