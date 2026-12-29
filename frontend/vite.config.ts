import { defineConfig } from "vite";

export default defineConfig({
  define: { CESIUM_BASE_URL: JSON.stringify("/cesium/") },
  build: {
    rollupOptions: {
      output: { manualChunks: { cesium: ["cesium"] } },
    },
  },
});
