import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import wgslVitePlugin from "@vgpu/wgsl/loader-vite";

export default defineConfig({
  plugins: [react(), wgslVitePlugin()],
  server: {
    port: 5173,
    host: "127.0.0.1",
    proxy: {
      "/api": {
        target: process.env.VITE_API_PROXY_TARGET || "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: true,
  },
});
