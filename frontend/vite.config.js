import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { readFileSync } from "node:fs";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    ...(process.env.ROUTEWISE_TLS_CERT && process.env.ROUTEWISE_TLS_KEY ? {
      https: { cert: readFileSync(process.env.ROUTEWISE_TLS_CERT), key: readFileSync(process.env.ROUTEWISE_TLS_KEY) },
    } : {}),
    proxy: {
      "/api": {
        target: process.env.ROUTEWISE_API_TARGET || "http://127.0.0.1:8000",
        changeOrigin: false,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
