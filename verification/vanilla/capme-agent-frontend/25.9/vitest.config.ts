import { fileURLToPath } from "node:url";

export default {
  cacheDir: "/tmp/vite-vanilla-25.9",
  test: {
    root: fileURLToPath(new URL(".", import.meta.url)),
    include: ["*.vanilla.test.ts"],
    environment: "node",
  },
};
