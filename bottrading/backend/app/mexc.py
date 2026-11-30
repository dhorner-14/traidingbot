"""Cliente de DATOS PÚBLICOS de MEXC (sin claves). No existe ninguna ruta de órdenes reales en este proyecto.

Lista blanca: solo `GET` y solo las rutas públicas de lectura de `ALLOWED_PATHS`. Cualquier otro método, ruta o
parámetro de firma lanza `RealTradingBlocked` ANTES de hacer la solicitud, y el intento se notifica (`on_blocked`)
para que quede registrado.
"""
from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass

import requests

from .errors import InvalidCandleData, MexcUnavailable, RealTradingBlocked

DAY_MS = 86_400_000
# Intervalos verificados contra MEXC (2026-11-30): 1d, 4h, 60m y 15m responden; «1h» NO existe (código -1121).
INTERVAL_MS = {"1d": DAY_MS, "4h": 4 * 3_600_000, "60m": 3_600_000, "15m": 900_000}


def interval_ms(interval: str) -> int:
    if interval not in INTERVAL_MS:
        raise InvalidCandleData(f"Intervalo no soportado: {interval!r}. Opciones: {list(INTERVAL_MS)}.")
    return INTERVAL_MS[interval]

# Únicas rutas permitidas (datos públicos de mercado; ninguna requiere clave).
ALLOWED_PATHS = frozenset({"/api/v3/klines", "/api/v3/ticker/price", "/api/v3/depth", "/api/v3/exchangeInfo"})
ALLOWED_METHODS = frozenset({"GET"})
# Parámetros que solo usan las rutas privadas/firmadas de MEXC: su presencia delata un intento de operar.
SIGNED_PARAMS = frozenset({"signature", "recvwindow", "apikey", "api_key"})
PUBLIC_HOSTS = frozenset({"api.mexc.com"})


@dataclass(frozen=True)
class Candle:
    open_time: int      # ms UTC
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time: int     # ms UTC


def parse_klines(rows, symbol: str, step_ms: int = DAY_MS) -> list[Candle]:
    if not isinstance(rows, list):
        raise InvalidCandleData(f"{symbol}: respuesta inesperada de MEXC ({str(rows)[:120]}). Revisa el símbolo.")
    out = []
    for r in rows:
        if not isinstance(r, (list, tuple)) or len(r) < 6:
            raise InvalidCandleData(f"{symbol}: cada vela debe traer ≥6 campos; recibida {r!r}.")
        try:
            ot = int(r[0])
            ct = int(r[6]) if len(r) > 6 else ot + step_ms - 1
            out.append(Candle(ot, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5]), ct))
        except (TypeError, ValueError) as exc:
            raise InvalidCandleData(f"{symbol}: vela con valores no numéricos {r!r}.") from exc
    return out


def validate_candles(candles: list[Candle], symbol: str, step_ms: int = DAY_MS):
    """Velas cerradas válidas: precios finitos y positivos, OHLC coherente, sin duplicados, en orden y SIN huecos
    (la serie debe avanzar exactamente un intervalo por vela). Los huecos no se rellenan (docs/DATOS.md)."""
    if not candles:
        raise InvalidCandleData(f"{symbol}: MEXC no devolvió velas cerradas.")
    prev = None
    for c in candles:
        vals = (c.open, c.high, c.low, c.close)
        if not all(math.isfinite(v) and v > 0 for v in vals) or not math.isfinite(c.volume) or c.volume < 0:
            raise InvalidCandleData(f"{symbol}: vela {c.open_time} con precios no finitos/no positivos o volumen negativo.")
        if c.high < max(c.open, c.low, c.close) or c.low > min(c.open, c.high, c.close):
            raise InvalidCandleData(f"{symbol}: vela {c.open_time} con high/low incoherentes.")
        if prev is not None:
            if c.open_time == prev:
                raise InvalidCandleData(f"{symbol}: velas duplicadas en {c.open_time}.")
            if c.open_time < prev:
                raise InvalidCandleData(f"{symbol}: velas desordenadas ({c.open_time} < {prev}).")
            if c.open_time - prev != step_ms:
                raise InvalidCandleData(f"{symbol}: hueco en la serie ({step_ms // 60_000} min) entre {prev} y {c.open_time}; "
                                        "no se rellena: espera datos completos o amplía la consulta.")
        prev = c.open_time


class MexcClient:
    def __init__(self, base_url="https://api.mexc.com", timeout=10.0, retries=3, base_delay=1.0,
                 sleep=time.sleep, session=None, clock=time.time,
                 on_blocked: Callable[[str], None] | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout, self.retries, self.base_delay = timeout, retries, base_delay
        self._sleep, self.http, self._clock = sleep, session or requests.Session(), clock
        self.on_blocked = on_blocked

    def guard(self, method: str, path: str, params: dict | None = None):
        """Bloquea todo lo que no sea lectura pública. Se llama antes de cualquier solicitud HTTP."""
        params = params or {}
        why = None
        if method.upper() not in ALLOWED_METHODS:
            why = f"método {method.upper()} no permitido (solo GET de datos públicos)"
        elif path not in ALLOWED_PATHS:
            why = f"ruta {path} fuera de la lista blanca de datos públicos"
        elif any(k.lower() in SIGNED_PARAMS for k in params):
            why = "parámetros de firma o de clave: corresponden a rutas privadas"
        if why:
            msg = f"Solicitud a MEXC bloqueada: {why}. Este bot es solo Paper y no puede operar en real."
            if self.on_blocked:
                self.on_blocked(msg)
            raise RealTradingBlocked(msg)

    def request(self, method: str, path: str, params: dict | None = None):
        """Punto único de salida hacia MEXC: primero la lista blanca, después la solicitud con reintentos."""
        self.guard(method, path, params)
        return self._get(path, params or {})

    def _get(self, path: str, params: dict):
        self.guard("GET", path, params)            # defensa en profundidad: también aquí
        last = "sin detalle"
        rate_limited = False
        for attempt in range(self.retries):
            try:
                r = self.http.get(f"{self.base_url}{path}", params=params, timeout=self.timeout)
                if r.status_code == 429:
                    rate_limited, last = True, "límite de solicitudes (HTTP 429)"
                elif r.status_code >= 500:
                    rate_limited, last = False, f"error del servidor HTTP {r.status_code}"
                elif r.status_code >= 400:
                    raise MexcUnavailable(f"MEXC rechazó la solicitud ({r.status_code}): {r.text[:150]}. "
                                          f"Revisa el símbolo/parámetros {params}.")
                else:
                    return r.json()
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
                rate_limited, last = False, f"{type(exc).__name__}"
            except ValueError:  # JSON inválido
                rate_limited, last = False, "respuesta no es JSON válido"
            if attempt < self.retries - 1:
                self._sleep(self.base_delay * 2 ** attempt)
        raise MexcUnavailable(f"MEXC no respondió tras {self.retries} intentos ({last}). Se pausan las decisiones nuevas; "
                              "revisa conexión o espera y pulsa Iniciar.", rate_limited=rate_limited)

    def closed_candles(self, symbol: str, limit: int = 60, interval: str = "1d") -> list[Candle]:
        """Últimas velas CERRADAS del intervalo (excluye la vela en curso). Tiempos en ms UTC."""
        step = interval_ms(interval)
        rows = self._get("/api/v3/klines", {"symbol": symbol, "interval": interval, "limit": min(limit + 1, 500)})
        candles = parse_klines(rows, symbol, step)
        now_ms = int(self._clock() * 1000)
        closed = [c for c in candles if c.open_time + step <= now_ms]
        validate_candles(closed, symbol, step)
        return closed[-limit:]

    def depth(self, symbol: str, limit: int = 100) -> dict:
        """Libro de órdenes público (`/api/v3/depth`, verificado: límite máx. efectivo 2000 niveles por lado)."""
        data = self._get("/api/v3/depth", {"symbol": symbol, "limit": max(5, min(int(limit), 1000))})
        if not isinstance(data, dict) or not data.get("bids") or not data.get("asks"):
            raise InvalidCandleData(f"{symbol}: libro de órdenes vacío o con formato inesperado.")
        return {"bids": data["bids"], "asks": data["asks"], "timestamp": data.get("timestamp")}

    def price(self, symbol: str) -> float:
        data = self._get("/api/v3/ticker/price", {"symbol": symbol})
        try:
            p = float(data["price"])
        except (KeyError, TypeError, ValueError) as exc:
            raise InvalidCandleData(f"{symbol}: respuesta de precio inválida {str(data)[:100]}.") from exc
        if not math.isfinite(p) or p <= 0:
            raise InvalidCandleData(f"{symbol}: precio no válido {p}.")
        return p
