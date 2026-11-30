// WP-19: prueba unitaria de la reconexión. Ejecutar: npm test  (node --test --experimental-strip-types)
import { test } from "node:test";
import assert from "node:assert/strict";
import { backoffDelay, LiveSocket, MAX_DELAY_MS } from "../src/liveSocket.ts";
import type { LiveState, SocketLike } from "../src/liveSocket.ts";

class FakeWS implements SocketLike {
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((ev: { data: string }) => void) | null = null;
  onclose: ((ev: { code: number }) => void) | null = null;
  onerror: (() => void) | null = null;
  url: string;
  constructor(url: string) { this.url = url; }
  send(d: string) { this.sent.push(d); }
  close() { this.onclose?.({ code: 1000 }); }
}

function harness() {
  const sockets: FakeWS[] = [];
  const timers: { fn: () => void; ms: number }[] = [];
  const states: LiveState[] = [];
  const msgs: unknown[] = [];
  const ls = new LiveSocket({
    url: "ws://host/ws", key: "secreta", rand: () => 0.5,          // rand 0.5 → jitter 0
    create: (u) => { const s = new FakeWS(u); sockets.push(s); return s; },
    schedule: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    cancel: () => undefined,
    onState: (s) => states.push(s), onMessage: (m) => msgs.push(m),
  });
  return { ls, sockets, timers, states, msgs };
}

test("backoff exponencial 1, 2, 4… con tope de 30 s y jitter acotado", () => {
  assert.deepEqual([0, 1, 2, 3, 4, 5, 6, 10].map((a) => backoffDelay(a, () => 0.5)), [1000, 2000, 4000, 8000, 16000, 30000, 30000, 30000]);
  for (let a = 0; a < 12; a++) {
    for (const r of [0, 0.25, 0.999]) {
      const d = backoffDelay(a, () => r);
      const base = Math.min(MAX_DELAY_MS, 1000 * 2 ** a);
      assert.ok(d >= Math.max(500, base * 0.8) - 1 && d <= Math.min(MAX_DELAY_MS, base * 1.2) + 1, `${a}/${r}: ${d}`);
    }
  }
});

test("la clave va en el primer mensaje, nunca en la URL", () => {
  const h = harness();
  h.ls.start();
  const ws = h.sockets[0];
  assert.equal(ws.url, "ws://host/ws");
  ws.onopen?.();
  assert.deepEqual(JSON.parse(ws.sent[0]), { type: "auth", key: "secreta" });
});

test("reconecta con espera creciente, pasa a sondeo y vuelve a conectado", () => {
  const h = harness();
  h.ls.start();
  h.sockets[0].onmessage?.({ data: JSON.stringify({ type: "hello" }) });
  assert.equal(h.ls.state, "conectado");
  for (let i = 0; i < 4; i++) {                       // el servidor cae: 4 cierres seguidos
    h.sockets[h.sockets.length - 1].onclose?.({ code: 1006 });
    h.timers[h.timers.length - 1].fn();
  }
  assert.deepEqual(h.timers.map((t) => t.ms), [1000, 2000, 4000, 8000]);
  assert.deepEqual(h.states, ["conectado", "reconectando", "sondeo"]);
  const last = h.sockets[h.sockets.length - 1];
  last.onmessage?.({ data: JSON.stringify({ type: "hello" }) });
  assert.equal(h.ls.state, "conectado");
  assert.equal(h.ls.attempt, 0);                      // el contador se reinicia al reconectar
  last.onmessage?.({ data: JSON.stringify({ type: "decision", data: { symbol: "BTCUSDT" } }) });
  last.onmessage?.({ data: JSON.stringify({ type: "ping" }) });
  assert.equal(h.msgs.length, 1);                     // el latido no se reenvía a la app
});

test("clave rechazada (4401): sondeo sin insistir; stop() no reconecta", () => {
  const h = harness();
  h.ls.start();
  h.sockets[0].onclose?.({ code: 4401 });
  assert.equal(h.ls.state, "sondeo");
  assert.equal(h.timers.length, 0);
  const h2 = harness();
  h2.ls.start();
  h2.ls.stop();
  assert.equal(h2.timers.length, 0);
});
