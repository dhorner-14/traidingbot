import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";

// WP-18: gráfico de velas (SVG propio) con SMA20, Bollinger, RSI, MACD, niveles SL/TP y marcadores de operaciones.
// Estados: cargando (esqueleto), error con «Reintentar», vacío. La clave solo vive en memoria (prop).
interface Bar { t: number; o: number; h: number; l: number; c: number; v: number }
type Series = (number | null)[];
interface Marker { t: number; tipo: "entrada" | "salida"; precio: number | null; motivo: string | null; pnl: number | null }
interface ChartData {
  symbol: string; interval: string; n: number; candles: Bar[];
  indicadores: { sma20: Series; bb_upper: Series; bb_middle: Series; bb_lower: Series; rsi14: Series; macd: Series; macd_signal: Series; macd_hist: Series; atr14: Series; vwap: Series };
  marcadores: Marker[];
  niveles: { sl: number | null; tp: number | null; entrada: number | null; pendientes: { precio: number | null }[] };
}
type Toggle = "sma" | "bb" | "vwap" | "niveles" | "rsi" | "macd";
const LABEL: Record<Toggle, string> = { sma: "SMA20", bb: "Bollinger", vwap: "VWAP", niveles: "SL / TP", rsi: "RSI", macd: "MACD" };
// WP-24: temporalidades solo para el gráfico; las decisiones siempre usan velas diarias cerradas.
const INTERVALS = ["1d", "4h", "60m", "15m"] as const;
type Interval = (typeof INTERVALS)[number];
const IV_LABEL: Record<Interval, string> = { "1d": "Diario", "4h": "4 h", "60m": "1 h", "15m": "15 min" };
// Los botones hacen de leyenda: misma muestra de color que la serie que activan.
const SWATCH: Partial<Record<Toggle, string>> = { sma: "#257de0", bb: "#f47230", vwap: "#00b894", rsi: "#257de0" };

const day = (t: number) => new Date(t).toISOString().slice(0, 10);
const stamp = (t: number, iv: string) => (iv === "1d" ? day(t) : new Date(t).toISOString().slice(0, 16).replace("T", " ") + " UTC");
const fmt = (v: number | null | undefined, d = 2) => (v == null ? "—" : v.toLocaleString("es", { maximumFractionDigits: d }));

function path(vals: Series, x: (i: number) => number, y: (v: number) => number): string {
  let d = "", pen = false;
  vals.forEach((v, i) => {
    if (v == null) { pen = false; return; }
    d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    pen = true;
  });
  return d;
}

export default function CandleChart({ symbol, mode, apiKey }: { symbol: string; mode: string; apiKey: string }) {
  const [data, setData] = useState<ChartData | null>(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);
  const [on, setOn] = useState<Record<Toggle, boolean>>({ sma: true, bb: true, vwap: true, niveles: true, rsi: true, macd: false });
  const [iv, setIv] = useState<Interval>("1d");
  const [hover, setHover] = useState<number | null>(null);
  const [table, setTable] = useState(false);
  const [width, setWidth] = useState(720);
  const box = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const d = await api<ChartData>(`/api/candles?symbol=${symbol}&interval=${iv}&limit=200&mode=${mode}`, apiKey);
      setData(d); setErr("");
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "No se pudo cargar el gráfico.");
    } finally {
      setLoading(false);
    }
  }, [symbol, mode, apiKey, iv]);

  useEffect(() => { setData(null); load(); const id = setInterval(load, 60000); return () => clearInterval(id); }, [load]);
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(300, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const toolbar = (
    <>
    <div className="seg" role="group" aria-label="Temporalidad del gráfico (las decisiones siempre son diarias)">
      {INTERVALS.map((x) => <button key={x} aria-pressed={iv === x} onClick={() => setIv(x)}>{IV_LABEL[x]}</button>)}
    </div>
    <div className="toolbar" role="group" aria-label="Indicadores del gráfico">
      {(Object.keys(LABEL) as Toggle[]).map((k) => (
        <button key={k} aria-pressed={on[k]} className={on[k] ? "chip on" : "chip"} onClick={() => setOn({ ...on, [k]: !on[k] })}>
          {SWATCH[k] && <span className="swatch" style={{ background: SWATCH[k] }} aria-hidden="true" />}{LABEL[k]}
        </button>
      ))}
      <button className="chip" aria-pressed={table} onClick={() => setTable(!table)}>{table ? "Ver gráfico" : "Ver tabla"}</button>
    </div>
    </>
  );

  if (loading && !data) {
    return <div ref={box} className="candle-box"><div className="skeleton" aria-busy="true" aria-label="Cargando gráfico de velas" /><p className="hint">Cargando velas de {symbol}…</p></div>;
  }
  if (err && !data) {
    return (
      <div ref={box} className="candle-box">
        {toolbar}
        <div className="msg error" role="alert">No se pudo cargar el gráfico ({IV_LABEL[iv]}): {err}</div>
        <button className="primary" onClick={load}>Reintentar</button>
      </div>
    );
  }
  if (!data || data.candles.length === 0) {
    return <div ref={box} className="candle-box"><p className="empty">Todavía no hay velas cerradas para {symbol}.</p><button onClick={load}>Reintentar</button></div>;
  }

  // Ventana visible según el ancho (≈ 6 px por vela, entre 40 y 200)
  const nVis = Math.min(data.candles.length, Math.max(40, Math.min(200, Math.floor(width / 6))));
  const off = data.candles.length - nVis;
  const bars = data.candles.slice(off);
  const sl = <T,>(s: T[]) => s.slice(off);
  const I = data.indicadores;
  const W = width, PAD = { l: 8, r: 58, t: 10, b: 18 };
  const hMain = W < 520 ? 220 : 300, hSub = 80;
  const lv = data.niveles;
  const levelVals = on.niveles ? [lv.sl, lv.tp, lv.entrada].filter((v): v is number => v != null) : [];
  const bandVals = on.bb ? [...sl(I.bb_upper), ...sl(I.bb_lower)].filter((v): v is number => v != null) : [];
  const lo = Math.min(...bars.map((b) => b.l), ...levelVals, ...bandVals);
  const hi = Math.max(...bars.map((b) => b.h), ...levelVals, ...bandVals);
  const span = hi - lo || 1;
  const step = (W - PAD.l - PAD.r) / bars.length;
  const x = (i: number) => PAD.l + i * step + step / 2;
  const y = (v: number) => PAD.t + (1 - (v - lo) / span) * (hMain - PAD.t - PAD.b);
  const bodyW = Math.max(1, step * 0.6);
  const idxOf = new Map(bars.map((b, i) => [b.t, i]));
  const h = hover != null ? bars[hover] : null;
  const onMove = (e: React.MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const i = Math.floor(((e.clientX - r.left) / r.width * W - PAD.l) / step);
    setHover(i >= 0 && i < bars.length ? i : null);
  };
  const last = bars[bars.length - 1];

  return (
    <div ref={box} className="candle-box">
      {toolbar}
      {err && <div className="msg warn" role="status">Actualización fallida ({err}); se muestran los últimos datos. <button onClick={load}>Reintentar</button></div>}
      {table ? (
        <div className="table-wrap">
          <table>
            <caption>Últimas 20 velas cerradas de {symbol} ({IV_LABEL[iv]})</caption>
            <thead><tr><th>Fecha</th><th>Apertura</th><th>Máximo</th><th>Mínimo</th><th>Cierre</th><th>SMA20</th><th>RSI14</th></tr></thead>
            <tbody>
              {bars.slice(-20).reverse().map((b) => { const i = data.candles.indexOf(b); return (
                <tr key={b.t}><td>{day(b.t)}</td><td>{fmt(b.o)}</td><td>{fmt(b.h)}</td><td>{fmt(b.l)}</td><td>{fmt(b.c)}</td><td>{fmt(I.sma20[i])}</td><td>{fmt(I.rsi14[i], 1)}</td></tr>
              ); })}
            </tbody>
          </table>
        </div>
      ) : (
        <>
          <div className="chart-tip" aria-live="polite">
            {h ? <>{stamp(h.t, data.interval)} · A {fmt(h.o)} · M {fmt(h.h)} · m {fmt(h.l)} · C <b>{fmt(h.c)}</b>
              {on.sma && <> · SMA20 {fmt(I.sma20[off + hover!])}</>}{on.rsi && <> · RSI {fmt(I.rsi14[off + hover!], 1)}</>}</>
              : <>{symbol} · {IV_LABEL[iv]} · último cierre <b>{fmt(last.c)}</b> ({stamp(last.t, data.interval)}) · pasa el cursor sobre una vela</>}
          </div>
          <svg viewBox={`0 0 ${W} ${hMain}`} width="100%" role="img" onMouseMove={onMove} onMouseLeave={() => setHover(null)}
            aria-label={`Velas diarias de ${symbol}: ${bars.length} velas, último cierre ${fmt(last.c)}. Usa «Ver tabla» para los valores.`}>
            {[0, 0.25, 0.5, 0.75, 1].map((f) => { const v = lo + f * span; return (
              <g key={f}><line x1={PAD.l} x2={W - PAD.r} y1={y(v)} y2={y(v)} className="grid" /><text x={W - PAD.r + 4} y={y(v) + 3} className="chart-axis">{fmt(v, v < 10 ? 4 : 0)}</text></g>
            ); })}
            {on.bb && <path d={path(sl(I.bb_upper), x, y) + path(sl(I.bb_lower), x, y)} className="ind-bb" fill="none" />}
            {bars.map((b, i) => {
              const up = b.c >= b.o;
              return (
                <g key={b.t} className={up ? "cdl up" : "cdl down"}>
                  <line x1={x(i)} x2={x(i)} y1={y(b.h)} y2={y(b.l)} />
                  <rect x={x(i) - bodyW / 2} width={bodyW} y={y(Math.max(b.o, b.c))} height={Math.max(1, Math.abs(y(b.o) - y(b.c)))} rx={Math.min(2, bodyW / 4)} />
                </g>
              );
            })}
            {on.sma && <path d={path(sl(I.sma20), x, y)} className="ind-sma" fill="none" />}
            {on.vwap && I.vwap.length > 0 && <path d={path(sl(I.vwap), x, y)} className="ind-vwap" fill="none" />}
            {on.niveles && lv.sl != null && <g className="lvl sl"><line x1={PAD.l} x2={W - PAD.r} y1={y(lv.sl)} y2={y(lv.sl)} /><text x={W - PAD.r + 4} y={y(lv.sl) + 3}>SL {fmt(lv.sl)}</text></g>}
            {on.niveles && lv.tp != null && <g className="lvl tp"><line x1={PAD.l} x2={W - PAD.r} y1={y(lv.tp)} y2={y(lv.tp)} /><text x={W - PAD.r + 4} y={y(lv.tp) + 3}>TP {fmt(lv.tp)}</text></g>}
            {data.marcadores.map((m, k) => {
              const i = idxOf.get(m.t);
              if (i == null) return null;
              const b = bars[i];
              const buy = m.tipo === "entrada";
              const yy = buy ? y(b.l) + 12 : y(b.h) - 12;
              return <path key={k} className={buy ? "mk buy" : "mk sell"} d={buy ? `M${x(i)},${yy - 8}l5,8h-10z` : `M${x(i)},${yy + 8}l5,-8h-10z`}><title>{`${m.tipo} ${day(m.t)} a ${fmt(m.precio)}${m.motivo ? ` (${m.motivo})` : ""}`}</title></path>;
            })}
            {hover != null && <line x1={x(hover)} x2={x(hover)} y1={PAD.t} y2={hMain - PAD.b} className="crosshair" />}
            <text x={PAD.l} y={hMain - 4} className="chart-axis">{day(bars[0].t)}</text>
            <text x={W - PAD.r} y={hMain - 4} textAnchor="end" className="chart-axis">{day(last.t)}</text>
          </svg>
          {on.rsi && (
            <svg viewBox={`0 0 ${W} ${hSub}`} width="100%" role="img" aria-label={`RSI 14 de ${symbol}: ${fmt(I.rsi14[I.rsi14.length - 1], 1)}`}>
              {[30, 70].map((v) => <line key={v} x1={PAD.l} x2={W - PAD.r} y1={4 + (1 - v / 100) * (hSub - 8)} y2={4 + (1 - v / 100) * (hSub - 8)} className="grid" />)}
              <path d={path(sl(I.rsi14), x, (v) => 4 + (1 - v / 100) * (hSub - 8))} className="ind-rsi" fill="none" />
              <text x={W - PAD.r + 4} y={14} className="chart-axis">RSI {fmt(I.rsi14[I.rsi14.length - 1], 1)}</text>
            </svg>
          )}
          {on.macd && (() => {
            const hs = sl(I.macd_hist), ml = sl(I.macd), sg = sl(I.macd_signal);
            const vals = [...hs, ...ml, ...sg].filter((v): v is number => v != null);
            const m = Math.max(...vals.map(Math.abs), 1e-9);
            const ym = (v: number) => hSub / 2 - (v / m) * (hSub / 2 - 4);
            return (
              <svg viewBox={`0 0 ${W} ${hSub}`} width="100%" role="img" aria-label={`MACD de ${symbol}`}>
                <line x1={PAD.l} x2={W - PAD.r} y1={hSub / 2} y2={hSub / 2} className="grid" />
                {hs.map((v, i) => v == null ? null : <rect key={i} x={x(i) - bodyW / 2} width={bodyW} y={Math.min(ym(v), hSub / 2)} height={Math.abs(ym(v) - hSub / 2)} className={v >= 0 ? "hist up" : "hist down"} />)}
                <path d={path(ml, x, ym)} className="ind-sma" fill="none" />
                <path d={path(sg, x, ym)} className="ind-bb" fill="none" />
                <text x={W - PAD.r + 4} y={14} className="chart-axis">MACD</text>
              </svg>
            );
          })()}
          <p className="hint">Velas cerradas de MEXC ({IV_LABEL[iv]}, horas en UTC). ▲ entrada, ▼ salida. Las líneas SL/TP son de la posición abierta. Las decisiones del bot siempre usan velas diarias.</p>
        </>
      )}
    </div>
  );
}
