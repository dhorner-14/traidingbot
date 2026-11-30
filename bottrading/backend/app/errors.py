"""Excepciones específicas del bot. Cada mensaje explica qué pasó y cómo resolverlo."""


class BotError(Exception):
    pass


class MexcUnavailable(BotError):
    def __init__(self, message, rate_limited=False):
        super().__init__(message)
        self.rate_limited = rate_limited


class InvalidCandleData(BotError):
    pass


class StaleDataError(BotError):
    pass


class OllamaUnavailable(BotError):
    pass


class LLMDeadlineExceeded(OllamaUnavailable):
    """Se agotó el tiempo total de la decisión (todas las llamadas, reintentos y esperas incluidos)."""


class InvalidLLMResponse(BotError):
    pass


class ModelContractError(BotError):
    pass


class ConfigError(BotError):
    pass


class RealTradingBlocked(BotError):
    """Se intentó usar una ruta o método de MEXC que no es de datos públicos (p. ej. órdenes o rutas firmadas).
    El bot es solo Paper: la solicitud se bloquea ANTES de enviarse y el intento se registra."""
    pass
