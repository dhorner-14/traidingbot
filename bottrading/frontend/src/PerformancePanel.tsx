import type { Metrics } from "./types";

const pct = (v: number | null | undefined, d = 1) => (v == null ? "no definido" : `${(v * 100).toFixed(d)} %`);
const num = (v: number | null | undefined, d = 2) => (v == null ? "no definido" : v.toFixed(d));
const usd = (v: number) => v.toLocaleString("es-MX", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

/** Panel «Desempeño» (WP-3): todas las cifras vienen de /api/metrics; aquí solo se formatean. */
export default function PerformancePanel({ m }: { m: Metrics | null }) {
  if (!m) return <p className="empty">Cargando métricas…</p>;
  const ic = m.win_rate_ic95;
  const be = m.equilibrio;
  return (
    <div>
      {m.muestra_pequena && (
        <p role="note" className="msg warn">
          Muestra pequeña: {m.operaciones} operaciones cerradas (menos de 30). El acierto y sus derivados son muy inestables; lee el intervalo, no el punto.
        </p>
      )}
      <section className="tiles" aria-label="Métricas de desempeño">
        <div>
          <span className="label">Acierto (IC 95 % Wilson)</span>
          <strong>{pct(m.win_rate)}</strong>
          <small>{ic ? `${pct(ic[0])} – ${pct(ic[1])}` : "sin operaciones"}</small>
        </div>
        <div>
          <span className="label">Acierto de equilibrio</span>
          <strong>{pct(be?.acierto_equilibrio)}</strong>
          <small>costo ida y vuelta {pct(be?.costo_ida_vuelta, 3)}</small>
        </div>
        <div><span className="label">Expectativa por operación</span><strong>{m.expectativa_usdt == null ? "no definido" : `${usd(m.expectativa_usdt)} USDT`}</strong></div>
        <div><span className="label">Profit factor</span><strong>{num(m.profit_factor)}</strong></div>
        <div><span className="label">RR neto</span><strong>{num(m.rr_neto)}</strong></div>
        <div><span className="label">Sharpe (diario, √365)</span><strong>{num(m.sharpe)}</strong></div>
        <div>
          <span className="label">Drawdown máximo</span>
          <strong>{pct(m.max_drawdown)}</strong>
          <small>{m.max_drawdown_duracion_velas != null ? `${m.max_drawdown_duracion_velas} velas` : ""}</small>
        </div>
        <div><span className="label">Exposición al mercado</span><strong>{pct(m.exposicion, 0)}</strong></div>
        <div>
          <span className="label">Costos totales</span>
          <strong>{usd(m.costos.total ?? 0)} USDT</strong>
          <small>comisión {usd(m.costos.comisiones ?? 0)} · spread {usd(m.costos.spread ?? 0)} · desliz. {usd(m.costos.deslizamiento ?? 0)}</small>
        </div>
      </section>
      <p className="hint">Perfil de costos: {m.cost_profile}. {m.operaciones} operaciones cerradas en {m.velas} velas. Las métricas incluyen comisiones, spread y deslizamiento.</p>
    </div>
  );
}
