import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// `npm run dev` proxies /api to the FastAPI backend; `npm run build` writes to dist/.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { port: 5173, proxy: { "/api": "http://localhost:8001" } },
  build: { outDir: "dist", chunkSizeWarningLimit: 1500 },
});
