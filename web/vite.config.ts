import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the API runs on :8000; in production Caddy serves both from one origin.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: { "/api": "http://localhost:8000", "/health": "http://localhost:8000" },
  },
  // The production CSP refuses data: fonts, so nothing is inlined.
  build: { assetsInlineLimit: 0, outDir: "dist", sourcemap: false },
});
