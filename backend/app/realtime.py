"""Tiempo real (WP-19): hub de publicación hacia los WebSocket y fuente de precios por sondeo.

- `Hub.publish(channel, data)` es seguro desde cualquier hilo (el agente corre en su propio hilo): encola con
  `loop.call_soon_threadsafe`. Cada cliente tiene una cola acotada; si se llena se descarta el mensaje más viejo.
- Canales: status, price, decision, order, event. Latido cada 20 s.
- `PollingPriceFeed`: implementación de `PriceFeed` que consulta el ticker REST público (`/api/v3/ticker/price`, ya
  en la lista blanca de mexc.py) cada `price_poll_seconds`. No se usa el WebSocket de MEXC (ver docs/API.md).
"""
from __future__ import annotations

import asyncio
import threading
import time
from typing import Protocol

CHANNELS = ("status", "price", "decision", "order", "event")
HEARTBEAT_S = 20.0
AUTH_TIMEOUT_S = 5.0
QUEUE_MAX = 200


class Hub:
    def __init__(self):
        self.loop: asyncio.AbstractEventLoop | None = None
        self._clients: set[asyncio.Queue] = set()
        self._lock = threading.Lock()

    def attach(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=QUEUE_MAX)
        with self._lock:
            self._clients.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue):
        with self._lock:
            self._clients.discard(q)

    @property
    def clients(self) -> int:
        return len(self._clients)

    def _deliver(self, msg: dict):
        with self._lock:
            clients = list(self._clients)
        for q in clients:
            if q.full():
                try:
                    q.get_nowait()                      # descarta el más viejo: un cliente lento no frena al bot
                except asyncio.QueueEmpty:
                    pass
            q.put_nowait(msg)

    def publish(self, channel: str, data) -> None:
        if channel not in CHANNELS:
            raise ValueError(f"Canal desconocido: {channel}")
        loop = self.loop
        if loop is None or loop.is_closed() or not self._clients:
            return
        msg = {"type": channel, "ts": time.time(), "data": data}
        try:
            loop.call_soon_threadsafe(self._deliver, msg)
        except RuntimeError:                            # el loop se cerró entre la comprobación y la llamada
            pass


class PriceFeed(Protocol):
    def start(self) -> None: ...
    def stop(self) -> None: ...


class PollingPriceFeed:
    """Sondeo del ticker REST público cada `interval_s` (5–10 s respeta con holgura los límites de MEXC)."""

    def __init__(self, mexc, symbols: list[str], publish, interval_s: float = 10.0, on_error=None):
        self.mexc, self.symbols, self.publish, self.interval = mexc, symbols, publish, interval_s
        self.on_error = on_error
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def poll_once(self) -> dict:
        prices = {}
        for s in self.symbols:
            try:
                prices[s] = float(self.mexc.price(s))
            except Exception as exc:                    # una caída de MEXC no debe tumbar el hilo
                if self.on_error:
                    self.on_error(f"{s}: {type(exc).__name__}")
        if prices:
            self.publish("price", prices)
        return prices

    def _run(self):
        while not self._stop.wait(self.interval):
            self.poll_once()

    def start(self):
        if self.interval <= 0 or (self._thread and self._thread.is_alive()):
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="price-feed", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
