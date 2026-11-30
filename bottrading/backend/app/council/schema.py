"""Salida estructurada de cada agente del consejo (WP-13): esquema JSON para Ollama y validación con Pydantic."""
from __future__ import annotations

import json
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from ..errors import InvalidLLMResponse

VOTES = ("confirmar", "vetar", "abstener")
AGENTS = ("tecnico", "riesgo", "regimen", "sentimiento")

VOTE_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "agente": {"type": "string", "enum": list(AGENTS)},
        "voto": {"type": "string", "enum": list(VOTES)},
        "confianza": {"type": "number", "minimum": 0, "maximum": 1},
        "razon": {"type": "string", "maxLength": 200},
    },
    "required": ["agente", "voto", "confianza", "razon"],
}


class Vote(BaseModel):
    agente: Literal["tecnico", "riesgo", "regimen", "sentimiento"]
    voto: Literal["confirmar", "vetar", "abstener"]
    confianza: float = Field(ge=0.0, le=1.0)
    razon: str = Field(min_length=1, max_length=200)


def parse_vote(content: str, agent: str) -> Vote:
    """Valida la respuesta de un agente. Cualquier desviación (acción que no sea confirmar/vetar/abstener, confianza
    fuera de [0, 1], otro agente, campos faltantes) → InvalidLLMResponse."""
    try:
        data = json.loads(content)
    except (TypeError, ValueError) as exc:
        raise InvalidLLMResponse(f"{agent}: el LLM no devolvió JSON válido: {str(content)[:120]!r}.") from exc
    if not isinstance(data, dict):
        raise InvalidLLMResponse(f"{agent}: el JSON del LLM no es un objeto.")
    try:
        v = Vote(**data)
    except (ValidationError, TypeError) as exc:
        raise InvalidLLMResponse(f"{agent}: voto con campos o valores inválidos: {str(exc)[:200]}") from exc
    if v.agente != agent:
        raise InvalidLLMResponse(f"Se consultó al agente {agent!r} y respondió como {v.agente!r}.")
    return v
