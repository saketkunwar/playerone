import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const desk = fileURLToPath(new URL("../../src/desktop", import.meta.url));
const mod = (name: string): string => `${desk}/node_modules/${name}`;

// Uses the desk's own node_modules (no install here). Pages: the tour (index.html) and the real desk (desk.html).
export default defineConfig({
  root: fileURLToPath(new URL(".", import.meta.url)),
  base: "./",
  plugins: [react()],
  cacheDir: fileURLToPath(new URL(".vite-cache", import.meta.url)),
  resolve: {
    alias: {
      "@desk": `${desk}/src`,
      react: mod("react"),
      "react-dom": mod("react-dom"),
      "markdown-it": mod("markdown-it"),
      mermaid: mod("mermaid"),
    },
  },
  build: {
    outDir: fileURLToPath(new URL("../dist/capme", import.meta.url)),
    emptyOutDir: true,
    chunkSizeWarningLimit: 4000,
    rollupOptions: {
      input: {
        index: fileURLToPath(new URL("index.html", import.meta.url)),
        desk: fileURLToPath(new URL("desk.html", import.meta.url)),
      },
    },
  },
});
