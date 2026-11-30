export type Mode = "live" | "replay";
export type AgentStatus = "stopped" | "running" | "paused";

export interface Decision {
  decision_source?: "reglas" | "consejo" | "fallback" | "abstencion" | null;
  id: number;
  mode: Mode;
  symbol: string;
  candle_date: string;
  price: number;
  forecast: number;
  delta: number;
  signal: string;
  strategy: "llm" | "model";
  llm_action: string | null;
  llm_reason: string | null;
  final_action: "comprar" | "mantener" | "vender";
  risk_status: "ok" | "ajustado" | "bloqueado" | "rechazado";
  risk_reason: string;
  latency_ms: number | null;
  exec_price: number;
  dist_sma20: number | null;
  vol20: number | null;
  sl_price?: number | null;
  tp_price?: number | null;
  size_notional?: number | null;
  risk_amount?: number | null;
  rr_net?: number | null;
  invalidation_rule?: string | null;
  entry_order_type?: string | null;
  exit_reason?: string | null;
}

export interface SymbolState {
  cash: number;
  qty: number;
  equity: number;
  last_price: number;
  mark_price: number | null;      // precio de mercado de la última revisión (solo en vivo)
  in_position: boolean;
  last_decision: Decision | null;
}

export interface Status {
  mode: Mode;
  status: AgentStatus;
  pause_reason: string;
  halted: boolean;
  last_check: string | null;      // ISO UTC de la última revisión de MEXC
  poll_seconds: number;
  use_llm: boolean;
  total_equity: number;
  total_cash: number;
  initial_capital: number;
  symbols: Record<string, SymbolState>;
  models: { symbol: string; version: string; type: string }[];
  risk: Record<string, number | string[]> & { delta: Record<string, number> };
  llm: { model: string; url: string };
}

export interface EquityPoint { candle_time: number; equity: number }
export interface EventRow { id: number; ts: string; level: "info" | "warn" | "error"; component: string; kind: string; message: string; symbol: string | null }

export interface Metrics {
  mode: Mode;
  symbol: string | null;
  cost_profile: string;
  velas: number;
  operaciones: number;
  muestra_pequena: boolean;
  win_rate: number | null;
  win_rate_ic95: [number, number] | null;
  expectativa_usdt: number | null;
  profit_factor: number | null;
  rr_neto: number | null;
  max_drawdown: number | null;
  max_drawdown_duracion_velas: number | null;
  sharpe: number | null;
  rendimiento_total: number | null;
  exposicion: number | null;
  costos: { comisiones: number; spread: number; deslizamiento: number; total: number };
  equilibrio?: { acierto_equilibrio: number | null; acierto_observado: number | null; costo_ida_vuelta: number; n: number };
}

export interface Flag { activo: boolean; motivo: string; desde: string }
export interface Limit { valor: number; tope: number; alcanzado: boolean }
export interface RiskStatus {
  mode: Mode;
  kill_switch: Flag;
  bloqueo_global: Flag;
  bloqueo_por_simbolo: Record<string, Flag>;
  limites: Record<string, Limit> & { perdida_diaria_simbolo: { tope: number } };
  patrimonio_total: number;
}

export interface LlmHealth {
  disponible: boolean; url: string; modelo: string; modelo_descargado: boolean; latencia_ms: number;
  error: string | null; failure_mode: string | null; fallback_policy: string | null; url_local_o_privada: boolean;
}
