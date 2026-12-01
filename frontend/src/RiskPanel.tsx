import type { Limit, RiskStatus } from "./types";

const pct = (v: number) => `${(v * 100).toFixed(2)} %`;
const LABEL: Record<string, string> = {
  perdida_diaria_portafolio: "Pérdida diaria del portafolio",
  drawdown_diario: "Drawdown diario",
  drawdown_maximo: "Drawdown desde el máximo",
  racha_perdidas: "Pérdidas consecutivas",
  posiciones_abiertas: "Posiciones abiertas",
};

interface Props {
  r: RiskStatus | null;
  busy: boolean;
  onKill: () => void;
  onRearm: () => void;
}

/** Panel de riesgo (WP-6): cada límite con su valor y su tope, kill switch y rearme con confirmación. */
export default function RiskPanel({ r, busy, onKill, onRearm }: Props) {
  if (!r) return <p className="empty">Cargando riesgo…</p>;
  const blockedSymbols = Object.entries(r.bloqueo_por_simbolo).filter(([, v]) => v.activo);
  const anyBlock = r.kill_switch.activo || r.bloqueo_global.activo || blockedSymbols.length > 0;
  return (
    <div>
      {r.kill_switch.activo && <p role="alert" className="msg error">Kill switch activo desde {r.kill_switch.desde}: {r.kill_switch.motivo}. Las salidas (SL/TP) siguen funcionando.</p>}
      {r.bloqueo_global.activo && <p role="alert" className="msg error">Bloqueo global: {r.bloqueo_global.motivo}. Compras bloqueadas en todos los pares.</p>}
      {blockedSymbols.map(([s, v]) => (
        <p key={s} role="alert" className="msg warn">{s} bloqueado: {v.motivo}.</p>
      ))}
      <table>
        <thead><tr><th>Límite</th><th>Actual</th><th>Tope</th><th>Estado</th></tr></thead>
        <tbody>
          {Object.keys(LABEL).filter((k) => k in r.limites).map((k) => {
            const v = r.limites[k] as Limit;
            const count = k === "racha_perdidas" || k === "posiciones_abiertas";
            return (
              <tr key={k}>
                <td>{LABEL[k]}</td>
                <td>{count ? v.valor : pct(v.valor)}</td>
                <td>{count ? v.tope : pct(v.tope)}</td>
                <td>{v.alcanzado ? "Alcanzado" : "OK"}</td>
              </tr>
            );
          })}
          <tr><td>Pérdida diaria por par</td><td>—</td><td>{pct(r.limites.perdida_diaria_simbolo.tope)}</td><td>{blockedSymbols.length ? `${blockedSymbols.length} bloqueado(s)` : "OK"}</td></tr>
        </tbody>
      </table>
      <div className="controls">
        <button className="danger" disabled={busy || r.kill_switch.activo} onClick={onKill}>Kill switch</button>
        <button disabled={busy || !anyBlock} onClick={onRearm}>Rearmar</button>
      </div>
      <p className="hint">Un bloqueo impide comprar, nunca vender. Iniciar no desbloquea: rearmar es una acción explícita.</p>
    </div>
  );
}
