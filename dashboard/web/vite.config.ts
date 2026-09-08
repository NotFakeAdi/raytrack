import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The browser talks to FastAPI and to nothing else. In development that means
// proxying /admin/api to the bot rather than pointing the app at a database --
// there is deliberately no path by which this frontend could reach Postgres.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false },
  server: {
    port: 5173,
    proxy: {
      "/admin/api": {
        target: process.env.RAYTRACK_API ?? "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
});
