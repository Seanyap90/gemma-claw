/* Ship 1 item 3 (CAPABILITY-GAP-LOOP-SHIPS.md): "closure notification when a
   capability graduates." There is no per-user identity in this app (single
   shared X-API-Key, no accounts) -- so "notify each unique requester" here
   means "surface it once, next time the app is open," not per-account
   delivery. There is also no stored link between a capability_gaps row and
   the capability that eventually resolved it, so the match is a live,
   client-side heuristic (token overlap between the gap's free-text
   description and the capability's label) rather than a persisted relation
   -- a false negative just means no notification (safe); a false positive
   surfaces an unrelated capability, which is obvious at a glance from the
   title, so the cost of either direction is low. */

import type { Capability } from "../types";
import { capabilityLabel } from "./capabilityLabels";
import type { CapabilityGapRecord } from "./client";

export interface GapClosure {
  gap: CapabilityGapRecord;
  capability: Capability;
}

const STOPWORDS = new Set([
  "a", "an", "the", "to", "for", "of", "and", "or", "i", "you", "it", "its",
  "that", "this", "with", "on", "in", "be", "do", "does", "can", "want",
  "wish", "would", "like", "system", "capability", "me", "my", "into", "from",
  "is", "are", "as", "so", "what", "when", "each", "given", "based",
]);

function tokenize(text: string): Set<string> {
  return new Set(
    (text || "")
      .toLowerCase()
      .replace(/[^a-z0-9\s_]/g, " ")
      .split(/[\s_]+/)
      .filter((w) => w.length > 2 && !STOPWORDS.has(w)),
  );
}

function overlapScore(gapTokens: Set<string>, capTokens: Set<string>): number {
  if (gapTokens.size === 0 || capTokens.size === 0) return 0;
  let shared = 0;
  for (const w of capTokens) if (gapTokens.has(w)) shared++;
  return shared / Math.min(gapTokens.size, capTokens.size);
}

const MATCH_THRESHOLD = 0.5;

export function findGapClosures(
  gaps: CapabilityGapRecord[],
  activeCapabilities: Capability[],
): GapClosure[] {
  const closures: GapClosure[] = [];
  for (const gap of gaps) {
    const gapTokens = tokenize(`${gap.description ?? ""} ${gap.requested_name}`);
    if (gapTokens.size === 0) continue;
    let best: { capability: Capability; score: number } | null = null;
    for (const cap of activeCapabilities) {
      const label = capabilityLabel(cap.name);
      const capTokens = tokenize(`${cap.name.replace(/_/g, " ")} ${label.title} ${label.blurb}`);
      const score = overlapScore(gapTokens, capTokens);
      if (score >= MATCH_THRESHOLD && (!best || score > best.score)) {
        best = { capability: cap, score };
      }
    }
    if (best) closures.push({ gap, capability: best.capability });
  }
  return closures;
}
