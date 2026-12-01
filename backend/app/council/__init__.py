"""Consejo de agentes LLM (WP-13 a WP-17): votan confirmar / vetar / abstener sobre entradas candidatas."""
from .coordinator import FORMULA, coordinate
from .council import Council, CouncilConfig
from .schema import AGENTS, VOTE_JSON_SCHEMA, Vote, parse_vote

__all__ = ["AGENTS", "Council", "CouncilConfig", "FORMULA", "VOTE_JSON_SCHEMA", "Vote", "coordinate", "parse_vote"]
