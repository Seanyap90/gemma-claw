/**
 * DD-2-6 contract guard: noteChat.ts acts on decide-stage results by question
 * id and option key (`DECISION`), and those are defined as DATA in the learner
 * agent's `decide` block in goclaw/goclaw.json5 (goclaw treats them as opaque,
 * I-DD6). Nothing else ties the two together, and a missing decision means
 * "today's behaviour" -- so a rename there would silently switch DD-2-6 off.
 * This test makes it fail loudly instead.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { DECISION, sessionKeyForNote } from "./noteChat";

const GOCLAW_JSON5 = resolve(__dirname, "..", "..", "..", "..", "goclaw", "goclaw.json5");

/** The learner (default) agent's decide block, as raw JSON5 text. */
function learnerDecideBlock(): string {
  const text = readFileSync(GOCLAW_JSON5, "utf-8");
  const start = text.indexOf('"id": "default"');
  const end = text.indexOf('"id": "operator"');
  expect(start).toBeGreaterThan(-1);
  const agent = text.slice(start, end > start ? end : undefined);
  const d = agent.indexOf('"decide"');
  expect(d, "the learner agent has a decide block").toBeGreaterThan(-1);
  return agent.slice(d);
}

function questionBlock(block: string, id: string): string {
  const at = block.indexOf(`"id": "${id}"`);
  expect(at, `decide question "${id}" is defined`).toBeGreaterThan(-1);
  const next = block.indexOf('"id": "', at + 1);
  return block.slice(at, next > at ? next : undefined);
}

describe("DD-2-6 decision contract with goclaw.json5", () => {
  it("the learner agent asks `intent` with the option keys noteChat acts on", () => {
    const q = questionBlock(learnerDecideBlock(), DECISION.intent);
    for (const key of [DECISION.diagnose, DECISION.other]) {
      expect(q, `intent option "${key}"`).toContain(`"key": "${key}"`);
    }
  });

  it("the learner agent asks `sufficient` with a `yes` option", () => {
    const q = questionBlock(learnerDecideBlock(), DECISION.sufficient);
    expect(q).toContain(`"key": "${DECISION.yes}"`);
  });

  it("the decide stage is enabled for the learner agent", () => {
    expect(learnerDecideBlock()).toMatch(/"enabled":\s*true/);
  });
});

/* Clear chat deletes a note's diagnosis episode by re-deriving the key the
   chat sends. If the two drift, every clear silently misses its episode and
   old evidence keeps feeding a chat that looks empty. */
describe("the note conversation key", () => {
  it("matches what media-worker deletes on Clear chat", () => {
    const episodes = readFileSync(
      resolve(__dirname, "..", "..", "..", "..", "media-worker", "capabilities", "diagnosis", "episodes.py"),
      "utf-8",
    );
    const body = episodes.slice(episodes.indexOf("def note_conversation_key"));
    const server = /return f"([^"]*)\{note_id\}([^"]*)"/.exec(body);
    expect(server, "note_conversation_key's format").not.toBeNull();
    expect(`${server![1]}abc${server![2]}`).toBe(sessionKeyForNote("abc"));
  });
});
