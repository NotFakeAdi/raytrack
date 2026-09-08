import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The browser talks to FastAPI and to nothing else. In development that means
// proxying /admin/api to the bot rather than pointing the app at a database --
// there is deliberately no path by which this frontend could reach Postgres.
export default defineConfig({
  // The app is served from /admin, not from the site root.
  //
  // Without this, Vite writes absolute asset URLs like /assets/index-XXX.js.
  // The bot only serves files under /admin, so both the script and the
  // stylesheet 404 and the page loads as a blank white screen with a correct
  // title -- the HTML arrives, nothing boots, and the console is the only
  // place that says why.
  base: "/admin/",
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
