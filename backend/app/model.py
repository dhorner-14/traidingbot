"""Modelo predictivo por símbolo: carga los artefactos de su carpeta y valida el contrato `features.json`.

Contrato v1 (regresión del protocolo), carpeta models/<SIMBOLO>/:
  features.json  variables, lags, model_version, model_type ('lineal' | 'mlp' | 'lstm'), delta (opcional)
  scaler.pkl     StandardScaler ajustado SOLO con TR
  model.pkl | model.keras
  → predict(cierres) = rendimiento esperado; la señal es pronóstico > delta del par.

Contrato v2 (WP-10, clasificador «TP antes que SL»), carpeta models/clasificador/ (un modelo para todos los pares):
  features.json  contract_version 2, output "probability", label "tp_before_sl", horizon_days, variables,
                 calibrator, p_min, model_version, artifacts_sha256 {archivo: sha256}
  scaler.pkl, model.pkl | model.keras, calibrator.pkl
  → predict_candles(velas OHLCV) = probabilidad calibrada en [0, 1]; la señal es probabilidad ≥ p_min (del contrato).

Los .pkl son código ejecutable: con `artifacts_sha256`, los hashes se verifican ANTES de abrir cualquier archivo y el
modelo se niega a cargar si alguno no coincide.
"""
from __future__ import annotations

import hashlib
import json
import pickle
from pathlib import Path

import numpy as np

from .errors import ModelContractError
from .features import compute_features

V2_REQUIRED = ("output", "label", "horizon_days", "variables", "calibrator", "p_min", "model_version", "artifacts_sha256")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class ForecastModel:
    def __init__(self, symbol: str, directory: Path):
        self.symbol = symbol
        self.dir = Path(directory)
        feat = self.dir / "features.json"
        if not feat.exists():
            raise ModelContractError(f"{symbol}: falta {feat}. Ejecuta el notebook (scaler/features) y scripts/export_baseline.py.")
        self.contract = json.loads(feat.read_text(encoding="utf-8"))
        self.variables = self.contract.get("variables")
        if not isinstance(self.variables, list) or not self.variables:
            raise ModelContractError(f"{symbol}: features.json sin lista 'variables'.")
        self.version = str(self.contract.get("model_version", "sin-version"))
        self.is_v2 = self.contract.get("contract_version") == 2 or self.contract.get("output") == "probability"
        if self.is_v2:
            self._check_v2()
        self.model_type = self.contract.get("model_type", "lineal")
        self._verify_hashes()                                  # antes de cualquier pickle.load
        try:
            with open(self.dir / "scaler.pkl", "rb") as fh:
                self.scaler = pickle.load(fh)  # archivo local de confianza (hash verificado si el contrato lo trae)
        except FileNotFoundError as exc:
            raise ModelContractError(f"{symbol}: falta scaler.pkl en {self.dir}.") from exc
        if getattr(self.scaler, "n_features_in_", None) != len(self.variables):
            raise ModelContractError(f"{symbol}: el escalador espera {getattr(self.scaler, 'n_features_in_', '?')} variables "
                                     f"y el contrato define {len(self.variables)}. No reutilices escalas sin reentrenar.")
        self.model = self._load_model()
        self.calibrator = None
        if self.is_v2:
            with open(self.dir / self.contract["calibrator"], "rb") as fh:
                self.calibrator = pickle.load(fh)

    # ------------------------------------------------------------------ contrato
    def _check_v2(self):
        from .dataset import feature_names
        missing = [k for k in V2_REQUIRED if k not in self.contract]
        if missing:
            raise ModelContractError(f"{self.symbol}: contrato v2 incompleto, faltan {missing}.")
        if self.contract["output"] != "probability" or self.contract["label"] != "tp_before_sl":
            raise ModelContractError(f"{self.symbol}: el contrato v2 debe declarar output 'probability' y label 'tp_before_sl'.")
        p_min = self.contract["p_min"]
        if not isinstance(p_min, (int, float)) or not 0 < p_min < 1:
            raise ModelContractError(f"{self.symbol}: p_min debe estar en (0, 1); es {p_min!r}.")
        if self.variables != feature_names():
            raise ModelContractError(f"{self.symbol}: las variables del contrato v2 no coinciden con dataset.feature_names().")
        pairs = self.contract.get("symbols")
        if pairs and self.symbol not in pairs:
            raise ModelContractError(f"{self.symbol}: el modelo no se entrenó con este par ({pairs}).")
        need = {"scaler.pkl", self.contract["calibrator"]}
        if not {"model.pkl", "model.keras"} & set(self.contract["artifacts_sha256"]):
            raise ModelContractError(f"{self.symbol}: artifacts_sha256 debe incluir model.pkl o model.keras.")
        if not need <= set(self.contract["artifacts_sha256"]):
            raise ModelContractError(f"{self.symbol}: artifacts_sha256 debe incluir {sorted(need)}.")

    def _verify_hashes(self):
        hashes = self.contract.get("artifacts_sha256")
        if not hashes:
            return
        for name, expected in hashes.items():
            path = self.dir / name
            if not path.exists():
                raise ModelContractError(f"{self.symbol}: falta el artefacto {name} declarado en el contrato.")
            if sha256_file(path) != expected:
                raise ModelContractError(f"{self.symbol}: el hash de {name} no coincide con el contrato. "
                                         "El archivo fue modificado: no se carga (los .pkl ejecutan código).")

    def _load_model(self):
        keras_path, pkl_path = self.dir / "model.keras", self.dir / "model.pkl"
        if keras_path.exists():
            try:
                from keras.models import load_model  # import tardío: solo si hay una red
            except ImportError as exc:
                raise ModelContractError("Hay model.keras pero keras/tensorflow no está instalado (ver requirements.txt).") from exc
            return load_model(keras_path)
        if pkl_path.exists():
            with open(pkl_path, "rb") as fh:
                return pickle.load(fh)
        raise ModelContractError(f"{self.symbol}: no hay model.keras ni model.pkl en {self.dir}.")

    # ------------------------------------------------------------------ uso
    @property
    def delta(self):
        return self.contract.get("delta")

    @property
    def threshold(self):
        """Umbral de la señal que viene del contrato v2 (p_min); None en v1 (el agente usa el delta del par)."""
        return float(self.contract["p_min"]) if self.is_v2 else None

    def info(self) -> dict:
        if self.is_v2:
            return {"symbol": self.symbol, "version": self.version, "type": "probabilidad", "variables": len(self.variables),
                    "delta_contrato": self.threshold, "label": "tp_before_sl", "horizon_days": self.contract["horizon_days"]}
        return {"symbol": self.symbol, "version": self.version, "type": self.model_type,
                "variables": len(self.variables), "delta_contrato": self.delta}

    def predict(self, closes) -> float:
        if self.is_v2:
            raise ModelContractError(f"{self.symbol}: el contrato v2 necesita velas OHLCV (predict_candles).")
        x = compute_features(closes, self.variables)
        xs = self.scaler.transform(x)
        if self.model_type == "lstm":
            xs = xs.reshape(1, xs.shape[1], 1)
        y = np.asarray(self.model.predict(xs, verbose=0) if self.model_type in ("mlp", "lstm") else self.model.predict(xs)).ravel()
        if y.size != 1 or not np.isfinite(y[0]):
            raise ModelContractError(f"{self.symbol}: la predicción no es un valor finito ({y}). Revisa escalas y datos.")
        return float(y[0])

    def predict_candles(self, candles) -> float:
        if not self.is_v2:
            return self.predict([c.close for c in candles])
        from .dataset import feature_matrix
        _, X = feature_matrix(candles[-160:])
        x = X[-1:]
        if not np.isfinite(x).all():
            raise ModelContractError(f"{self.symbol}: historia insuficiente para las {len(self.variables)} variables.")
        self.last_features = {n: float(v) for n, v in zip(self.variables, x[0])}   # para la bitácora (WP-20)
        xs = self.scaler.transform(x)
        if hasattr(self.model, "predict_proba"):
            raw = float(self.model.predict_proba(xs)[0, 1])
        else:                                                  # Keras: salida sigmoide
            raw = float(np.asarray(self.model.predict(xs, verbose=0)).ravel()[0])
        assert self.calibrator is not None, "contrato v2 sin calibrador cargado"
        p = float(np.asarray(self.calibrator.transform(np.array([raw]))).ravel()[0])
        if not np.isfinite(p) or not 0.0 <= p <= 1.0:
            raise ModelContractError(f"{self.symbol}: la probabilidad calibrada no está en [0, 1] ({p}).")
        return p


def load_models(models_dir: Path, symbols: list[str], kind: str = "protocolo") -> dict:
    """`protocolo`: models/<SIMBOLO>/ (contrato v1). `clasificador`: models/clasificador/ compartido (contrato v2)."""
    if kind == "clasificador":
        return {s: ForecastModel(s, Path(models_dir) / "clasificador") for s in symbols}
    if kind != "protocolo":
        raise ModelContractError(f"Conjunto de modelos desconocido: {kind!r} (protocolo | clasificador).")
    return {s: ForecastModel(s, Path(models_dir) / s) for s in symbols}
