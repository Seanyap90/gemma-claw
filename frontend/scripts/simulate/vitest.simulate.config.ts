import { defineConfig } from "vitest/config";
export default defineConfig({ test: { include: ["scripts/simulate/simulate-chat.test.ts"], environment: "node", testTimeout: 0 } });
