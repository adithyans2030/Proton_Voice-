import path from "node:path"
import tailwindcss from "@tailwindcss/vite"
import react from "@vitejs/plugin-react"
import { defineConfig } from "vite"

// The real StudyBot backend already exists and is tested (258 pytest tests, a 38-check
// real-browser smoke test) — the dev server proxies /api straight to it instead of mocking a
// separate contract. Because the browser only ever talks to this dev server's own origin,
// StudyBot's session cookie (HttpOnly, SameSite=Lax) and its Origin-check CSRF middleware behave
// exactly as they do in production; no CORS configuration needed on either side.
const BACKEND = "http://127.0.0.1:8000"

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": path.resolve(import.meta.dirname, "./src") },
  },
  server: {
    // This machine resolves "localhost" to ::1 (IPv6) only, which most tools (curl, Playwright)
    // don't try by default — bind the literal IPv4 loopback so http://127.0.0.1:<port> always works.
    host: "127.0.0.1",
    proxy: {
      "/api": { target: BACKEND, changeOrigin: true },
      "/manifest.webmanifest": { target: BACKEND, changeOrigin: true },
    },
  },
})
