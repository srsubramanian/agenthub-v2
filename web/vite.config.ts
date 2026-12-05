import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/v1": { target: "http://localhost:8000", ws: true },
    },
  },
  build: {
    // Micro-frontend: a library entry the portal shell mounts.
    lib: { entry: "src/mount.tsx", formats: ["es"], fileName: "team-hub" },
    rollupOptions: { external: [/^react($|\/)/, /^react-dom($|\/)/] },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test-setup.ts"],
  },
});
