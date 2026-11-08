import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

const repoRoot = fileURLToPath(new URL("../..", import.meta.url));

export default defineConfig({
  plugins: [react()],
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
