import { useEffect, useState } from "react";
import { api, ApiError } from "./api";

// WP-16: «¿Cómo se decidió?». Recorrido del pipeline, votos por agente y coordinación de una decisión.
interface AgentVote {
  agente: string; voto: "confirmar" | "vetar" | "abstener"; confianza: number; razon: string; peso: number;
  latencia_ms: number; prompt: { nombre: string; version: number; sha256: string } | null; origen: string;
}
interface Step { paso: string; [k: string]: unknown }
interface Coord {
  score: number; p_modelo: number | null; p_final: number | null; beta: number; theta: number; p_min: number | null;
  confirma: boolean; conflictos: { confirma: string; veta: string }[]; motivo: string; formula: string; acuerdo: string;
}
interface Trace { origen: string; pipeline: Step[]; agentes: AgentVote[]; coordinacion: Coord | null }
interface Detail { id: number; candle_date: string; symbol: string; agent_trace: Trace | null }

const STEP: Record<string, string> = {
  modelo: "Modelo", estrategia: "Estrategia", riesgo: "Riesgo (veto vinculante)", plan: "Plan de la operación",
  consejo: "Consejo de agentes", ejecucion: "Ejecución Paper",
};

function stepText(s: Step): string {
  const v = (k: string) => s[k];
  switch (s.paso) {
    case "modelo":
      return v("abstencion") ? `abstención: ${v("abstencion")}` :
        `${v("tipo")} ${typeof v("salida") === "number" ? (v("salida") as number).toFixed(4) : "—"} vs umbral ${v("umbral")} → señal ${v("senal")}`;
    case "estrategia": {
      const unmet = (v("incumplidas") as string[]) ?? [];
      return `régimen ${v("regimen")}; acción candidata «${v("accion_candidata")}»` + (unmet.length ? `; incumplidas: ${unmet.join(", ")}` : "");
    }
    case "riesgo": return `${v("estado")}: ${v("motivo")}`;
    case "plan": return `entrada ${v("entrada")} · SL ${v("sl")} · TP ${v("tp")} · RR neto ${Number(v("rr_neto")).toFixed(2)} · tamaño ${v("tamano") ?? "—"}`;
    case "consejo": return v("consultado") ? `${v("origen")}: ${v("resultado") ?? "sin respuesta"}` : "no consultado (solo se consulta con una entrada candidata aprobada por el riesgo)";
    case "ejecucion": return `${v("accion_final")} (${v("estado")})${v("salida") ? ` · salida por ${v("salida")}` : ""}`;
    default: return "";
  }
}

export default function DecisionTrace({ id, apiKey }: { id: number; apiKey: string }) {
  const [d, setD] = useState<Detail | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let alive = true;
    api<Detail>(`/api/decisions/${id}`, apiKey)
      .then((x) => { if (alive) { setD(x); setErr(""); } })
      .catch((e) => { if (alive) setErr(e instanceof ApiError ? e.message : "No se pudo cargar la traza."); });
    return () => { alive = false; };
  }, [id, apiKey]);

  if (err) return <section className="panel"><h3>¿Cómo se decidió?</h3><p className="risk bloqueado">{err}</p></section>;
  if (!d) return <section className="panel"><h3>¿Cómo se decidió?</h3><p className="hint">Cargando…</p></section>;
  const tr = d.agent_trace;
  if (!tr) return <section className="panel"><h3>¿Cómo se decidió?</h3><p className="hint">Decisión anterior al WP-16: sin traza.</p></section>;
  const c = tr.coordinacion;
  return (
    <section className="panel" aria-label="Cómo se decidió">
      <h3>¿Cómo se decidió? <small>{d.symbol} · {d.candle_date} · origen: {tr.origen}</small></h3>
      <ol className="pipeline">
        {tr.pipeline.map((s) => <li key={s.paso}><b>{STEP[s.paso] ?? s.paso}:</b> {stepText(s)}</li>)}
      </ol>
      {tr.agentes.length > 0 && (
        <table>
          <thead><tr><th>Agente</th><th>Voto</th><th>Confianza</th><th>Peso</th><th>Latencia</th><th>Prompt</th><th>Razón</th></tr></thead>
          <tbody>
            {tr.agentes.map((a) => (
              <tr key={a.agente}>
                <td>{a.agente}</td><td className={`vote ${a.voto}`}>{a.voto}</td><td>{a.confianza.toFixed(2)}</td>
                <td>{a.peso.toFixed(2)}</td><td>{a.latencia_ms ? `${(a.latencia_ms / 1000).toFixed(1)} s` : "—"}</td>
                <td>{a.prompt ? `v${a.prompt.version} · ${a.prompt.sha256.slice(0, 8)}` : a.origen}</td><td>{a.razon}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {c && (
        <p className="plan">
          <b>Coordinación ({c.acuerdo}):</b> score {c.score.toFixed(3)} (θ {c.theta}) · p modelo {c.p_modelo?.toFixed(3) ?? "—"} →
          p final {c.p_final?.toFixed(3) ?? "—"} (β {c.beta}, p_min {c.p_min ?? "—"}) · <b>{c.confirma ? "confirma" : "veta"}</b>: {c.motivo}.
          {c.conflictos.length > 0 && <> Conflictos: {c.conflictos.map((x) => `${x.confirma} confirma / ${x.veta} veta`).join("; ")}.</>}
          <br /><small>{c.formula}</small>
        </p>
      )}
    </section>
  );
}
