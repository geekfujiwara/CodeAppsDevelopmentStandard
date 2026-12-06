import { defineConfig } from "vite";
import path from "path";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { powerApps, POWER_APPS_CORS_ORIGINS } from "./plugins/plugin-power-apps";

// https://vite.dev/config/
export default defineConfig({
  assetsInclude: ["**/*.glb"],
  plugins: [
    react(),
    tailwindcss(),
    powerApps()
  ],
  base: "./",
  server: {
    cors: {
      origin: POWER_APPS_CORS_ORIGINS
    }
  },
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks: (id) => {
          // 3D エンジンはビューアを開いたときだけ読み込み、他ルートから参照しない。
          if (id.includes('/node_modules/three/')) return 'three-vendor'
        },
      },
    },
    chunkSizeWarningLimit: 1500,
  },
})
