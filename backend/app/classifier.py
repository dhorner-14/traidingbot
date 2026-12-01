"""Clasificador «TP antes que SL» (WP-9): modelos para el agente y regla de selección pre-registrada.

- `ProbLookupModel`: probabilidades ya calculadas fuera de muestra (por fecha de emisión) para el backtest. Permite
  comparar con el MISMO `Agent` modelos entrenados aquí y redes entrenadas en Colab sin instalar TensorFlow.
- `ClassifierModel`: modelo sklearn exportado (`model.pkl` + `contract.json`) que calcula las 28 variables con las
  velas OHLCV (`dataset.feature_matrix`). El contrato v2 con calibración y hash es el WP-10.
- `select_model`: regla 7 del pre-registro (docs/MODELO.md), en código.
"""
from __future__ import annotations

import math

import numpy as np

from .dataset import day, feature_matrix

COMPLEXITY = ["tasa_base", "logistica", "hgb", "mlp", "lstm"]


class ProbLookupModel:
    def __init__(self, symbol: str, probs: dict, threshold: float, name: str = "lookup"):
        self.symbol, self.probs, self.threshold, self.name = symbol, probs, threshold, name

    def predict_candles(self, candles) -> float:
        d = day(candles[-1].open_time)
        if d not in self.probs:
            raise KeyError(f"{self.name}/{self.symbol}: sin probabilidad para la emisión {d}")
        return float(self.probs[d])

    def predict(self, closes):                      # el agente usa predict_candles; esto evita usos accidentales
        raise TypeError("ProbLookupModel necesita velas (predict_candles)")

    def info(self) -> dict:
        return {"symbol": self.symbol, "version": self.name, "type": "probabilidad", "variables": 28,
                "delta_contrato": self.threshold}


class ClassifierModel:
    """Pipeline sklearn (escalador + clasificador) sobre las variables de `dataset.feature_matrix`."""

    def __init__(self, symbol: str, pipeline, variables: list[str], threshold: float, version: str):
        self.symbol, self.pipeline, self.variables = symbol, pipeline, variables
        self.threshold, self.version = threshold, version

    def predict_candles(self, candles) -> float:
        names, X = feature_matrix(candles[-160:])
        if names != self.variables:
            raise ValueError("Las variables del modelo no coinciden con dataset.feature_names()")
        x = X[-1:]
        if not np.isfinite(x).all():
            raise ValueError("Historia insuficiente para calcular las variables del clasificador")
        return float(self.pipeline.predict_proba(x)[0, 1])

    def info(self) -> dict:
        return {"symbol": self.symbol, "version": self.version, "type": "clasificador", "variables": len(self.variables),
                "delta_contrato": self.threshold}


def select_model(rows: list[dict]) -> dict:
    """Regla 7 del pre-registro.

    Cada fila: {modelo, brier_medio, brier_se, brier_va, pnl_va, pnl_se}. La tasa base debe estar presente.
    a) elegibles: Brier en VA < Brier en VA de la tasa base;
    b) mejor Brier medio y mejor PnL entre elegibles;
    c) el más simple (orden COMPLEXITY) con Brier medio ≤ mejor + 1 SE del mejor y PnL ≥ mejor − 1 SE del mejor.
    """
    by = {r["modelo"]: r for r in rows}
    base = by.get("tasa_base")
    if base is None:
        raise ValueError("Falta la tasa base para aplicar la regla de selección")
    eligible = [r for r in rows if r["modelo"] != "tasa_base" and r["brier_va"] < base["brier_va"]]
    if not eligible:
        return {"elegido": None, "elegibles": [], "motivo": "ningún candidato mejora el Brier de la tasa base en VA: "
                                                           "no hay señal predictiva"}
    best_b = min(eligible, key=lambda r: r["brier_medio"])
    best_p = max(eligible, key=lambda r: r["pnl_va"])
    ok = [r for r in eligible
          if r["brier_medio"] <= best_b["brier_medio"] + best_b["brier_se"]
          and r["pnl_va"] >= best_p["pnl_va"] - best_p["pnl_se"]]
    order = lambda r: COMPLEXITY.index(r["modelo"]) if r["modelo"] in COMPLEXITY else math.inf
    if not ok:
        return {"elegido": None, "elegibles": [r["modelo"] for r in eligible],
                "motivo": "ningún elegible queda a 1 SE del mejor en Brier y en PnL a la vez"}
    chosen = min(ok, key=order)
    return {"elegido": chosen["modelo"], "elegibles": [r["modelo"] for r in eligible],
            "dentro_de_1se": [r["modelo"] for r in ok], "mejor_brier": best_b["modelo"], "mejor_pnl": best_p["modelo"],
            "motivo": "el más simple dentro de 1 error estándar del mejor en Brier medio y en PnL neto de VA"}


# ------------------------------------------------------------------------------------------------ calibración (WP-10)
class PlattCalibrator:
    """Platt: regresión logística (2 parámetros) sobre el logit de la probabilidad sin calibrar."""

    def fit(self, p, y):
        from sklearn.linear_model import LogisticRegression
        self.lr = LogisticRegression(C=1e6, max_iter=1000).fit(_logit(p)[:, None], np.asarray(y, int))
        return self

    def transform(self, p) -> np.ndarray:
        return self.lr.predict_proba(_logit(p)[:, None])[:, 1]

    @property
    def params(self) -> dict:
        return {"a": float(self.lr.coef_[0, 0]), "b": float(self.lr.intercept_[0])}


class IsotonicCalibrator:
    def fit(self, p, y):
        from sklearn.isotonic import IsotonicRegression
        self.iso = IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(np.asarray(p, float), np.asarray(y, int))
        return self

    def transform(self, p) -> np.ndarray:
        return self.iso.predict(np.asarray(p, float))


def _logit(p) -> np.ndarray:
    p = np.clip(np.asarray(p, float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def reliability(y, p, bins: int = 10) -> dict:
    """Diagrama de confiabilidad por cuantiles de la probabilidad predicha, Brier y ECE (ponderado por bin)."""
    y, p = np.asarray(y, float), np.asarray(p, float)
    order = np.argsort(p, kind="stable")
    groups = [g for g in np.array_split(order, bins) if len(g)]
    rows = [{"p_media": float(p[g].mean()), "tasa_real": float(y[g].mean()), "n": int(len(g)),
             "p_min_bin": float(p[g].min()), "p_max_bin": float(p[g].max())} for g in groups]
    ece = sum(r["n"] * abs(r["p_media"] - r["tasa_real"]) for r in rows) / len(y)
    return {"bins": rows, "brier": float(np.mean((p - y) ** 2)), "ece": float(ece), "n": int(len(y))}
