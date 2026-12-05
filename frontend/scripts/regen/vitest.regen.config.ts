import { defineConfig } from "vitest/config";
export default defineConfig({ test: { include: [process.env.REGEN_TEST ?? "scripts/regen/regen-notes.test.ts"], environment: "node", testTimeout: 0 } });
