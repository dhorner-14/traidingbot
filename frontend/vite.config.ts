import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// En desarrollo, /api (y /ws, WP-19) se reenvían al backend para evitar CORS. BACKEND_URL no es secreta
// (por defecto http://127.0.0.1:8000). La API key NUNCA va en variables VITE_*: se escribe en la interfaz y vive
// solo en memoria.
declare const process: { env: Record<string, string | undefined> };   // sin @types/node
const backend = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { "/api": backend, "/ws": { target: backend.replace(/^http/, "ws"), ws: true } } },
});
