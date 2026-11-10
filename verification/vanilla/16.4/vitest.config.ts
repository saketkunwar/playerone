// Plain object config: this file lives outside src/desktop, so it must not import "vitest/config".
import { fileURLToPath } from "node:url";

const here = fileURLToPath(new URL(".", import.meta.url));
const desktop = fileURLToPath(new URL("../../../src/desktop", import.meta.url));

export default {
  cacheDir: `${desktop}/node_modules/.vite-vanilla-16.4`,
  resolve: {
    alias: {
      "fast-check": `${desktop}/node_modules/fast-check`,
      vitest: `${desktop}/node_modules/vitest`,
      "@desktop": `${desktop}/src`,
    },
  },
  server: { fs: { allow: [here, desktop, `${desktop}/../..`] } },
  test: {
    root: here,
    include: ["*.test.ts"],
    environment: "node",
  },
};
