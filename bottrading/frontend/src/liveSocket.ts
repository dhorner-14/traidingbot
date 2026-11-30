// WP-19: cliente WebSocket con reconexión exponencial (1, 2, 4… hasta 30 s, con jitter) y respaldo por sondeo.
// La clave NO va en la URL: se envía en el primer mensaje {"type":"auth","key":...}. Sin dependencias del DOM para
// poder probarlo con Node (tests/liveSocket.test.ts).

export type LiveState = "conectado" | "reconectando" | "sondeo";

export interface LiveMessage { type: string; ts?: number; data?: unknown }

export interface SocketLike {
  send(data: string): void;
  close(): void;
  onopen: (() => void) | null;
  onmessage: ((ev: { data: string }) => void) | null;
  onclose: ((ev: { code: number }) => void) | null;
  onerror: (() => void) | null;
}

export const MAX_DELAY_MS = 30_000;

/** Espera antes del reintento nº `attempt` (0 = primero): 1 s · 2^attempt, tope 30 s, jitter ±20 %. */
export function backoffDelay(attempt: number, rand: () => number = Math.random): number {
  const base = Math.min(MAX_DELAY_MS, 1000 * 2 ** Math.max(0, attempt));
  const jitter = base * 0.2 * (rand() * 2 - 1);
  return Math.max(500, Math.min(MAX_DELAY_MS, Math.round(base + jitter)));
}

export interface LiveSocketOptions {
  url: string;
  key: string;
  onMessage: (m: LiveMessage) => void;
  onState: (s: LiveState) => void;
  create?: (url: string) => SocketLike;
  schedule?: (fn: () => void, ms: number) => unknown;
  cancel?: (handle: unknown) => void;
  rand?: () => number;
  pollAfter?: number;           // intentos fallidos seguidos antes de pasar a «sondeo»
}

export class LiveSocket {
  state: LiveState = "reconectando";
  attempt = 0;
  delays: number[] = [];
  private ws: SocketLike | null = null;
  private timer: unknown = null;
  private stopped = false;
  private readonly o: LiveSocketOptions;

  constructor(opts: LiveSocketOptions) {
    this.o = opts;
  }

  private setState(s: LiveState) {
    if (s !== this.state) { this.state = s; this.o.onState(s); }
  }

  start() {
    this.stopped = false;
    this.connect();
  }

  stop() {
    this.stopped = true;
    if (this.timer != null) (this.o.cancel ?? ((h) => clearTimeout(h as number)))(this.timer);
    this.timer = null;
    this.ws?.close();
    this.ws = null;
  }

  private connect() {
    if (this.stopped) return;
    const create = this.o.create ?? ((u: string) => new WebSocket(u) as unknown as SocketLike);
    let ws: SocketLike;
    try {
      ws = create(this.o.url);
    } catch {
      this.retry();
      return;
    }
    this.ws = ws;
    ws.onopen = () => ws.send(JSON.stringify({ type: "auth", key: this.o.key }));
    ws.onmessage = (ev) => {
      let m: LiveMessage;
      try { m = JSON.parse(ev.data) as LiveMessage; } catch { return; }
      if (m.type === "hello") { this.attempt = 0; this.setState("conectado"); return; }
      if (m.type === "ping") return;
      this.o.onMessage(m);
    };
    ws.onerror = () => { /* el cierre posterior decide el reintento */ };
    ws.onclose = (ev) => {
      if (this.ws === ws) this.ws = null;
      if (this.stopped) return;
      if (ev.code === 4401) { this.setState("sondeo"); return; }   // clave rechazada: no insistir
      this.retry();
    };
  }

  private retry() {
    const d = backoffDelay(this.attempt, this.o.rand);
    this.delays.push(d);
    this.attempt += 1;
    this.setState(this.attempt > (this.o.pollAfter ?? 2) ? "sondeo" : "reconectando");
    this.timer = (this.o.schedule ?? ((fn, ms) => setTimeout(fn, ms)))(() => { this.timer = null; this.connect(); }, d);
  }
}
