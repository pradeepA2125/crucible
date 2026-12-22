import { defineConfig } from "vite";
import { resolve } from "node:path";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "./",
  build: {
    outDir: "dist",
    rollupOptions: {
      input: {
        index: resolve(__dirname, "index.html"),
        lifecycle: resolve(__dirname, "lifecycle.html"),
        godMode: resolve(__dirname, "god-mode.html"),
        screen: resolve(__dirname, "screen.html"),
        desktopApp: resolve(__dirname, "desktop-app.html"),
        desktopWelcome: resolve(__dirname, "desktop.html"),
        memory: resolve(__dirname, "memory.html"),
        graph: resolve(__dirname, "graph.html"),
        setup: resolve(__dirname, "setup.html"),
        settings: resolve(__dirname, "settings.html"),
      },
      output: {
        entryFileNames: "assets/[name].js",
        chunkFileNames: "assets/[name].js",
        assetFileNames: "assets/[name].[ext]",
      },
    },
  },
});
