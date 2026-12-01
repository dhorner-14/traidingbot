"""Coordinador determinista del consejo (WP-13). Código, no LLM.

    v_i = +1 (confirmar) | −1 (vetar) | 0 (abstener)
    score = Σ w_i · c_i · v_i                  (pesos normalizados: Σ w_i = 1, así score ∈ [−1, 1])
    p_final = σ(logit(p_modelo) + β · score)
    confirma ⇔ score ≥ θ  y  p_final ≥ p_min

El tamaño de la posición se calcula con p_modelo (WP-5), nunca con p_final: el LLM no influye en el tamaño.
Con un modelo de regresión (sin probabilidad) solo cuenta score ≥ θ.
"""
from __future__ import annotations

import math

from .schema import Vote

SIGN = {"confirmar": 1, "vetar": -1, "abstener": 0}
FORMULA = "score = Σ w_i·c_i·v_i; p_final = σ(logit(p_modelo) + β·score); confirma si score ≥ θ y p_final ≥ p_min"


def _logit(p: float) -> float:
    p = min(max(p, 1e-6), 1 - 1e-6)
    return math.log(p / (1 - p))


def normalize(weights: dict) -> dict:
    tot = sum(max(0.0, w) for w in weights.values())
    if tot <= 0:
        raise ValueError("Los pesos del consejo deben sumar más que 0")
    return {k: max(0.0, w) / tot for k, w in weights.items()}


def coordinate(votes: list[Vote], weights: dict, p_model: float | None, p_min: float | None, beta: float,
               theta: float) -> dict:
    w = normalize(weights)
    contrib = {v.agente: w.get(v.agente, 0.0) * v.confianza * SIGN[v.voto] for v in votes}
    score = sum(contrib.values())
    p_final = None
    if p_model is not None and math.isfinite(p_model):
        p_final = 1 / (1 + math.exp(-(_logit(p_model) + beta * score)))
    confirm = score >= theta and (p_final is None or p_min is None or p_final >= p_min)
    confirman = [v.agente for v in votes if v.voto == "confirmar"]
    vetan = [v.agente for v in votes if v.voto == "vetar"]
    abst = [v.agente for v in votes if v.voto == "abstener"]
    conflicts = [{"confirma": a, "veta": b} for a in confirman for b in vetan]
    if confirm:
        motivo = "acuerdo para confirmar" if not vetan else f"confirma pese al veto de {', '.join(vetan)} (score ≥ θ)"
    else:
        motivo = (f"veto: score {score:.3f} < θ {theta:g}" if score < theta
                  else f"p_final {p_final:.3f} < p_min {p_min:g}")
    return {"score": score, "contribuciones": contrib, "pesos": w, "p_modelo": p_model, "p_final": p_final,
            "beta": beta, "theta": theta, "p_min": p_min, "confirma": confirm, "confirman": confirman, "vetan": vetan,
            "abstienen": abst, "conflictos": conflicts, "motivo": motivo, "formula": FORMULA}
