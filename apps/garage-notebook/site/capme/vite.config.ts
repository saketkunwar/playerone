import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Relative asset paths, so the page works under /capme/ on any host and from a plain file server.
export default defineConfig({
  base: "./",
  plugins: [react()],
  build: { outDir: "build", emptyOutDir: true, sourcemap: false },
  test: { include: ["tests/**/*.test.{ts,tsx}"], environment: "node" },
});
