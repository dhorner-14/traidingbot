"""Consejo de agentes (WP-13): agentes de rol único consultados en serie y un coordinador determinista.

Se consulta SOLO cuando hay una entrada candidata que ya pasó la estrategia y el riesgo (WP-14). Cada agente recibe
únicamente los datos de su rol (`views`). Las llamadas son secuenciales (una GPU de 6 GB) y respetan un plazo total.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..errors import LLMDeadlineExceeded
from .coordinator import coordinate
from .schema import AGENTS, Vote


@dataclass
class CouncilConfig:
    agents: list = field(default_factory=lambda: list(AGENTS))
    weights: dict = field(default_factory=lambda: {a: 0.25 for a in AGENTS})
    beta: float = 1.0
    theta: float = 0.0
    timeout_s: float = 20.0                # por llamada
    deadline_s: float = 60.0               # total por decisión (llamadas, reintentos y esperas)
    failure_mode: str = "fallback"         # fallback | pause (WP-15)
    fallback_policy: str = "conservative"  # conservative | rules (WP-15)
    sentiment: dict = field(default_factory=lambda: {"enabled": True, "cache_hours": 6, "timeout_s": 5})


class Council:
    def __init__(self, llm, cfg: CouncilConfig, sentiment=None, weights_fn=None, clock=time.perf_counter):
        self.llm, self.cfg, self.sentiment = llm, cfg, sentiment
        self.weights_fn = weights_fn or (lambda: dict(cfg.weights))
        self._clock = clock

    def _deadline_for_llm(self, remaining: float) -> float | None:
        """Plazo absoluto en el reloj del cliente LLM (si tiene uno), para que sus reintentos no lo superen."""
        clock = getattr(self.llm, "_clock", None)
        return clock() + remaining if callable(clock) else None

    def decide(self, views: dict, p_model: float | None, p_min: float | None, weights: dict | None = None) -> dict:
        """Devuelve {'confirma', 'votos', 'coordinacion', 'prompts', 'latencia_ms'}. Propaga los fallos del LLM
        (OllamaUnavailable, LLMDeadlineExceeded, InvalidLLMResponse) para que el agente aplique el respaldo."""
        start = self._clock()
        weights = dict(weights) if weights is not None else self.weights_fn()   # vigentes ANTES de decidir (WP-17)
        votes, trace, refs = [], [], []
        for agent in self.cfg.agents:
            if agent == "sentimiento":
                view = dict(views.get(agent, {}))
                as_of = view.pop("as_of_ms", None)    # cierre de la vela que se decide: sin datos futuros
                data = self.sentiment.current(as_of) if self.sentiment is not None else None
                if data is None:                      # falla suave: abstención sin LLM
                    v = Vote(agente=agent, voto="abstener", confianza=0.0, razon="fuente de sentimiento no disponible")
                    votes.append(v)
                    trace.append({**v.model_dump(), "peso": weights.get(agent, 0.0), "latencia_ms": 0.0,
                                  "prompt": None, "origen": "sin_fuente"})
                    continue
                payload = {**view, "datos_externos": data}
            else:
                payload = views[agent]
            remaining = self.cfg.deadline_s - (self._clock() - start)
            if remaining <= 0:
                raise LLMDeadlineExceeded(f"Plazo total del consejo agotado ({self.cfg.deadline_s:g} s) antes de "
                                          f"consultar al agente {agent}.")
            t0 = self._clock()
            v = self.llm.vote(agent, payload, timeout=min(self.cfg.timeout_s, remaining),
                              deadline_at=self._deadline_for_llm(remaining))
            lat = (self._clock() - t0) * 1000
            ref = self.llm.prompt_refs([agent])[0]
            refs.append(ref)
            votes.append(v)
            trace.append({**v.model_dump(), "peso": weights.get(agent, 0.0), "latencia_ms": round(lat, 1),
                          "prompt": ref, "origen": "llm"})
            if self._clock() - start > self.cfg.deadline_s:
                raise LLMDeadlineExceeded(f"Plazo total del consejo agotado ({self.cfg.deadline_s:g} s).")
        coord = coordinate(votes, weights, p_model, p_min, self.cfg.beta, self.cfg.theta)
        return {"confirma": coord["confirma"], "votos": trace, "coordinacion": coord, "prompts": refs,
                "latencia_ms": round((self._clock() - start) * 1000, 1)}
