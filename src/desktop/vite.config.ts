import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const repoRoot = fileURLToPath(new URL("../..", import.meta.url));

export default defineConfig({
  plugins: [react()],
  cacheDir: fileURLToPath(new URL("node_modules/.vite", import.meta.url)),
  resolve: {
    // Tests live outside src/desktop, so bare imports must resolve to this project's node_modules.
    alias: {
      "fast-check": fileURLToPath(new URL("node_modules/fast-check", import.meta.url)),
      react: fileURLToPath(new URL("node_modules/react", import.meta.url)),
      "react-dom": fileURLToPath(new URL("node_modules/react-dom", import.meta.url)),
    },
  },
  // Only this project and tests/. Not the repo root: the dev server would then serve anything in it
  // (config/secrets.env, data/), and Vite's default deny list does not cover those.
  server: {
    fs: {
      allow: [
        fileURLToPath(new URL(".", import.meta.url)),
        fileURLToPath(new URL("../../tests", import.meta.url)),
      ],
    },
  },
  test: {
    // Test locations are repo-root relative (design "Repository layout").
    root: repoRoot,
    include: [
      "tests/unit/desktop/**/*.{test,spec}.{ts,tsx}",
      "tests/properties/desktop/**/*.{test,spec}.{ts,tsx}",
    ],
    environment: "node",
    passWithNoTests: true,
  },
});
