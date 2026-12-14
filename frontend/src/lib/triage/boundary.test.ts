/* Triage vertical boundary (TRIAGE-SPEC ADR-TR1, BC-8, BC-11): only main.tsx imports lib/triage;
   triage and learning never import each other. Same project-owned lint as lib/learning/boundary.test.ts. */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative, resolve } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = resolve(__dirname, "..", "..");
const TRIAGE = resolve(__dirname);
const LEARNING = resolve(SRC, "lib", "learning");
/* static `import x from "..."` and dynamic `import("...")` / `require("...")` */
const IMPORT_RE = /(?:from|import|require)\s*\(?\s*["']([^"']+)["']/g;

function walk(dir: string, acc: string[] = []): string[] {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, acc);
    else if (/\.(ts|tsx)$/.test(name)) acc.push(p);
  }
  return acc;
}

function importsInto(file: string, target: string, name: string, files: Record<string, string> = {}): string[] {
  const text = files[file] ?? readFileSync(file, "utf-8");
  const out: string[] = [];
  IMPORT_RE.lastIndex = 0;
  for (let m; (m = IMPORT_RE.exec(text)); ) {
    const spec = m[1];
    const abs = spec.startsWith(".") ? resolve(file, "..", spec) : "";
    if ((abs && (abs === target || abs.startsWith(target + "/"))) || spec.includes(`lib/${name}`)) out.push(spec);
  }
  return out;
}

/* built at runtime so the other verticals' boundary scans do not read these test strings as real imports */
const PLANT = (spec: string) => "imp" + "ort x fr" + "om \"" + spec + "\";";

const ALLOWED_IMPORTERS = new Set(["main.tsx"]);

export function offenders(files: string[], read: Record<string, string> = {}) {
  const bad: string[] = [];
  for (const f of files) {
    const rel = relative(SRC, f);
    const inTriage = f.startsWith(TRIAGE + "/");
    const inLearning = f.startsWith(LEARNING + "/");
    if (!inTriage && !ALLOWED_IMPORTERS.has(rel) && importsInto(f, TRIAGE, "triage", read).length) bad.push(`${rel} imports triage`);
    if (inTriage && importsInto(f, LEARNING, "learning", read).length) bad.push(`${rel} imports learning`);
    if (inLearning && importsInto(f, TRIAGE, "triage", read).length) bad.push(`${rel} (learning) imports triage`);
  }
  return bad;
}

describe("triage boundary", () => {
  it("only main.tsx imports lib/triage, and triage <-> learning never import each other", () => {
    expect(offenders(walk(SRC).filter((f) => !f.endsWith("boundary.test.ts")))).toEqual([]);
  });

  it("engine files carry no topic words (I-TR8)", () => {
    const FORBIDDEN = /\b(kubectl|kubernetes|k8s|pods?|kubelet|etcd|docker|crashloop\w*)\b/i;
    const hits = walk(TRIAGE)
      .filter((f) => !/\.test\.tsx?$/.test(f))
      .flatMap((f) => readFileSync(f, "utf-8").split("\n").filter((l) => FORBIDDEN.test(l)).map((l) => `${relative(SRC, f)}: ${l.trim()}`));
    expect(hits).toEqual([]);
  });

  it("a dynamic import of the vertical from outside is caught", () => {
    const fake = resolve(SRC, "pages", "Planted2.tsx");
    expect(offenders([fake], { [fake]: "const L = lazy(() => imp" + "ort(\"../lib/triage/TriagePage\"));" })).toEqual(["pages/Planted2.tsx imports triage"]);
  });

  it("a planted violation is caught", () => {
    const fake = resolve(SRC, "pages", "Planted.tsx");
    expect(offenders([fake], { [fake]: PLANT("../lib/triage/MapTab") })).toEqual(["pages/Planted.tsx imports triage"]);
    const t = resolve(TRIAGE, "Planted.tsx");
    expect(offenders([t], { [t]: PLANT("../learning/fsrs") })).toEqual(["lib/triage/Planted.tsx imports learning"]);
  });
});
