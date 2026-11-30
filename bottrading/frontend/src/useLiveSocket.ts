import { useEffect, useRef, useState } from "react";
import { LiveSocket } from "./liveSocket";
import type { LiveMessage, LiveState } from "./liveSocket";

// WP-19: conecta /ws con la clave en memoria. Mientras no haya socket, la app sigue con el sondeo de 5 s.
export function useLiveSocket(key: string, onMessage: (m: LiveMessage) => void): LiveState {
  const [state, setState] = useState<LiveState>("sondeo");
  const cb = useRef(onMessage);
  cb.current = onMessage;
  useEffect(() => {
    if (!key) { setState("sondeo"); return; }
    const proto = window.location.protocol === "https:" ? "wss" : "ws";
    const ls = new LiveSocket({ url: `${proto}://${window.location.host}/ws`, key,
      onMessage: (m) => cb.current(m), onState: setState });
    setState("reconectando");
    ls.start();
    return () => ls.stop();
  }, [key]);
  return state;
}
