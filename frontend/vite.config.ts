import { readFileSync } from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Frontend package versions shown on the About page.
const pkg = JSON.parse(readFileSync(new URL("./package.json", import.meta.url), "utf8"));

export default defineConfig({
  plugins: [react()],
  define: {
    __APP_VERSION__: JSON.stringify((process.env.NETSYNC_VERSION ?? "").trim() || pkg.version),
    __APP_DEPS__: JSON.stringify({ ...pkg.dependencies, vite: pkg.devDependencies.vite, tailwindcss: pkg.devDependencies.tailwindcss }),
    __APP_COMMIT__: JSON.stringify((process.env.NETSYNC_COMMIT ?? "").trim().slice(0, 12)),
    __BUILD_TIME__: JSON.stringify(new Date().toISOString()),
  },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://localhost:8000", ws: true },
    },
  },
});
