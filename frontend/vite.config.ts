import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// The API runs on 127.0.0.1:8000; the dev server forwards /api/* to it (SSE included).
export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
  test: {
    include: ["src/**/*.test.ts"],
    environment: "node",
  },
});
