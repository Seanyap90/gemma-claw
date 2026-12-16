import { afterEach, describe, expect, it, vi, beforeEach } from "vitest";
import type { ChatEvent, ChatSendParams } from "./goclawClient";
import type { CkoDigestChunk } from "../cko/client";
import {
  askAboutCorpus,
  askAboutScope,
  askAboutSource,
  dominantSourceId,
  decidedChitChat,
  decidedComputedFix,
  cappedHistory,
  citedChunks,
  compactChunk,
  r1WholeSourceQuestion,
  verificationPassages,
  hasPastedMaterial,
  decidedDiagnose,
  decidedInsufficient,
  wantsTroubleshooting,
  sessionKeyForNote,
  sessionKeyForScope,
  prepareLearnerText,
  collapseRepeatedLines,
  capLearnerText,
  anomalousRows,
  estimatePasteTokens,
  PASTE_MAX_TOKENS,
  namedSources,
  corpusAnchor,
  clearCorpusAnchors,
  isContextOverflow,
  TOO_LONG_TEXT,
  wholeSourceFits,
  isPasteOnly,
  withPasteOnlyAsk,
  PASTE_ONLY_ASK,
} from "./noteChat";
import type { CkoRetrieveResult } from "../cko/client";
import { ckoRetrieve, CkoError, ckoRunReasoningCapability, ckoPollCapabilityRun, ckoDecide, ckoDecisionDeclaration } from "../cko/client";
import { getEnginePrefs } from "../prefs";

/* Mock ckoRetrieve so tests don't make real HTTP calls. CkoError is kept real
   (re-exported from the mock factory) so instanceof checks in noteChat work. */
vi.mock("../cko/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../cko/client")>();
  return {
    ...actual,
    ckoRetrieve: vi.fn().mockResolvedValue([]),
    // DD-2-6 tests observe which capability ran; unmocked these would hit
    // the network and degrade to undefined -- same as a rejected mock.
    ckoRunReasoningCapability: vi.fn().mockRejectedValue(new Error("not in this test")),
    ckoPollCapabilityRun: vi.fn(),
    ckoDecide: vi.fn().mockRejectedValue(new Error("not in this test")),
    ckoDecisionDeclaration: vi.fn().mockRejectedValue(new Error("not in this test")),
  };
});

const mockCkoRetrieve = vi.mocked(ckoRetrieve);

/* getEnginePrefs is spied (real defaults unless a test overrides it) so the
   DD-2-4 tests can flip decideStageDisabled without a browser localStorage. */
vi.mock("../prefs", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../prefs")>();
  return { ...actual, getEnginePrefs: vi.fn(actual.getEnginePrefs) };
});
const mockPrefs = vi.mocked(getEnginePrefs);

/* A fake with just enough of GoclawClient's surface for chatSend, letting a
   test script the exact event sequence a real run would produce without a
   live goclaw container. */
class FakeClient {
  lastParams: ChatSendParams | null = null;
  private queued: ChatEvent[] = [];

  script(events: ChatEvent[]) {
    this.queued = events;
  }

  chatSend(params: ChatSendParams, onEvent: (ev: ChatEvent) => void): number {
    this.lastParams = params;
    for (const ev of this.queued) onEvent(ev);
    return 1;
  }
}

beforeEach(() => {
  mockCkoRetrieve.mockResolvedValue([]);
});

describe("wantsTroubleshooting (ADR-CR9 — synthesize_with_knowledge trigger)", () => {
  it("detects error/failure-shaped questions", () => {
    for (const t of [
      'error: error validating "pod.yaml": ValidationError(Pod.spec): unknown field "container"',
      "My pod is stuck in ImagePullBackOff / ErrImagePull. Not found.",
      "My container was OOMKilled, what do I do?",
      "kubectl: The connection to the server localhost:8080 was refused",
      "User cannot list pods: forbidden",
      "My Service returns no endpoints",
    ]) {
      expect(wantsTroubleshooting(t), t).toBe(true);
    }
  });

  it("detects how-to / help-shaped questions (the live Go-PATH and kubectl cases)", () => {
    for (const t of [
      "how do you set path of go after downloading Kind?",
      "how do i create a deployment named nginx with 3 replicas?",
      "why won't my deployment scale?",
      "how can I troubleshoot a crashing pod?",
      "my ingress isn't working, help me fix it",
    ]) {
      expect(wantsTroubleshooting(t), t).toBe(true);
    }
  });

  it("does NOT fire on a plain factual lookup (keeps grounded answers clean)", () => {
    for (const t of [
      "what is a ReplicationController?",
      "explain the difference between a ReplicaSet and a Deployment",
      "summarize the video about Kubernetes controllers",
      "who is this course by?",
    ]) {
      expect(wantsTroubleshooting(t), t).toBe(false);
    }
  });
});

describe("dominantSourceId (#1 capture loop — library-chat card home)", () => {
  const p = (source_id: string): CkoRetrieveResult => ({
    source_id,
    timestamp: null,
    content_type: "transcript",
    text: "",
    frame_path: null,
    chunk_index: 0,
  });

  it("returns undefined for no passages", () => {
    expect(dominantSourceId([])).toBeUndefined();
  });

  it("single-source answer -> that source", () => {
    expect(dominantSourceId([p("A"), p("A"), p("A")])).toBe("A");
  });

  it("multi-source answer -> the most-cited source", () => {
    // B (3) beats A (2) and C (1) even though A ranked first.
    expect(dominantSourceId([p("A"), p("A"), p("B"), p("B"), p("B"), p("C")])).toBe("B");
  });

  it("flat 1-1-1 spread -> the top-ranked passage's source (tie break)", () => {
    expect(dominantSourceId([p("A"), p("B"), p("C")])).toBe("A");
  });
});

describe("sessionKeyForNote", () => {
  it("is stable and namespaced per note", () => {
    expect(sessionKeyForNote("abc")).toBe("note-abc");
    expect(sessionKeyForNote("abc")).toBe(sessionKeyForNote("abc"));
    expect(sessionKeyForNote("abc")).not.toBe(sessionKeyForNote("def"));
  });
});

describe("askAboutSource", () => {
  it("grounds the question with the source_id and scopes the session to the note", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "The " }, { type: "text_delta", text: "answer." }, { type: "done" }]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutSource(client as any, "src-123", "note-1", "What happens at 2:00?");

    expect(client.lastParams?.sessionKey).toMatch(/^note-note-1-\d+$/);
    expect(client.lastParams?.text).toContain("src-123");
    expect(client.lastParams?.text).toContain("What happens at 2:00?");
  });

  it("returns the accumulated text and streams it via onToken", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "Hello " }, { type: "text_delta", text: "world." }, { type: "done" }]);
    const chunks: string[] = [];

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "n1", "hi", [], (d) => chunks.push(d));

    expect(result).toEqual({ text: "Hello world.", degraded: false });
    expect(chunks).toEqual(["Hello ", "world."]);
  });

  it("is not degraded when a retrieve.sh call succeeds", async () => {
    const client = new FakeClient();
    client.script([
      { type: "tool_call_start", tool: "bash", id: "t1", input: { command: "retrieve.sh --source_id=src-1" } },
      { type: "tool_result", tool: "bash", id: "t1", input: { command: "retrieve.sh --source_id=src-1" }, output: "chunks..." },
      { type: "text_delta", text: "Grounded answer." },
      { type: "done" },
    ]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "n1", "hi");
    expect(result).toEqual({ text: "Grounded answer.", degraded: false });
  });

  it("degrades to a stated outage, not the generated text, when every retrieval attempt fails (I-NC11)", async () => {
    const client = new FakeClient();
    client.script([
      { type: "tool_call_start", tool: "bash", id: "t1", input: { command: "retrieve.sh --source_id=src-1" } },
      {
        type: "tool_result",
        tool: "bash",
        id: "t1",
        input: { command: "retrieve.sh --source_id=src-1" },
        output: "",
        error: "connection refused",
      },
      // The model still produces prose despite the failed tool call -- this
      // text must NOT reach the user (I-NC11: never falls back to the
      // generated summary).
      { type: "text_delta", text: "I think the answer is probably..." },
      { type: "done" },
    ]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "n1", "hi");
    expect(result.degraded).toBe(true);
    expect(result.text).toContain("connection refused");
    expect(result.text).not.toContain("I think the answer is probably");
  });

  it("is not degraded when retrieve.sh fails but digest.sh (a fallback attempt) succeeds", async () => {
    const client = new FakeClient();
    client.script([
      { type: "tool_result", tool: "bash", id: "t1", input: { command: "retrieve.sh --source_id=src-1" }, output: "", error: "timed out" },
      { type: "tool_result", tool: "bash", id: "t2", input: { command: "digest.sh --source_id=src-1" }, output: "windowed digest..." },
      { type: "text_delta", text: "Grounded via digest." },
      { type: "done" },
    ]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "n1", "hi");
    expect(result).toEqual({ text: "Grounded via digest.", degraded: false });
  });

  it("ignores a tool call unrelated to retrieval for degradation purposes", async () => {
    const client = new FakeClient();
    client.script([
      { type: "tool_result", tool: "bash", id: "t1", input: { command: "memory_status.sh" }, output: "", error: "boom" },
      { type: "text_delta", text: "Unrelated answer." },
      { type: "done" },
    ]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "n1", "hi");
    expect(result).toEqual({ text: "Unrelated answer.", degraded: false });
  });

  it("rejects on a terminal error event", async () => {
    const client = new FakeClient();
    client.script([{ type: "error", message: "llm error: context exceeded" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await expect(askAboutSource(client as any, "src-1", "n1", "hi")).rejects.toThrow("context exceeded");
  });

  it("rejects on abort", async () => {
    const client = new FakeClient();
    client.script([{ type: "aborted" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await expect(askAboutSource(client as any, "src-1", "n1", "hi")).rejects.toThrow("Cancelled");
  });

  /* R1-specific cases */

  it("embeds pre-fetched passages verbatim in the sent grounding text", async () => {
    mockCkoRetrieve.mockResolvedValueOnce([
      { source_id: "src-1", chunk_index: 3, text: "The sky is blue.", timestamp: null, content_type: "transcript", frame_path: null },
    ]);
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "Blue." }, { type: "done" }]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutSource(client as any, "src-1", "n1", "what color is the sky?");

    expect(client.lastParams?.text).toContain("[source_id: src-1 | chunk: 3]");
    expect(client.lastParams?.text).toContain("The sky is blue.");
  });

  it("uses zero-hit escalation text (not a degrade) when ckoRetrieve returns []", async () => {
    mockCkoRetrieve.mockResolvedValueOnce([]);
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "No info found." }, { type: "done" }]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "n1", "hi");

    expect(result.degraded).toBe(false);
    // grounding text should include the zero-hit escalation instruction
    expect(client.lastParams?.text).toContain("retrieve.sh");
    expect(client.lastParams?.text).toContain("src-1");
  });

  it("returns a pre-flight degrade immediately when ckoRetrieve throws, without calling chatSend", async () => {
    mockCkoRetrieve.mockRejectedValueOnce(new CkoError("network timeout", { status: 503 }));
    const client = new FakeClient();

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "n1", "hi");

    expect(result.degraded).toBe(true);
    expect(result.text).toContain("network timeout");
    expect(client.lastParams).toBeNull(); // chatSend must NOT have been called
  });

  it("pre-fetch success masks a subsequent tool-failure degrade (R1 degrade rule)", async () => {
    mockCkoRetrieve.mockResolvedValueOnce([
      { source_id: "src-1", chunk_index: 0, text: "Some content.", timestamp: null, content_type: "transcript", frame_path: null },
    ]);
    const client = new FakeClient();
    client.script([
      { type: "tool_result", tool: "bash", id: "t1", input: { command: "retrieve.sh --source_id=src-1" }, output: "", error: "timed out" },
      { type: "text_delta", text: "Synthesized from pre-fetched passages." },
      { type: "done" },
    ]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "n1", "hi");

    // Pre-fetch succeeded → tool failure must NOT degrade
    expect(result.degraded).toBe(false);
    expect(result.text).toBe("Synthesized from pre-fetched passages.");
  });
});

describe("askAboutCorpus", () => {
  it("grounds with no source_id and forwards the caller-supplied session key (E-1, I-CR9)", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "Across your library..." }, { type: "done" }]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "What have I learned about Kubernetes?", "corpus-abc123");

    expect(client.lastParams?.sessionKey).toMatch(/^corpus-abc123-\d+$/);
    expect(client.lastParams?.sessionKey).not.toMatch(/^note-/);
    expect(client.lastParams?.text).not.toContain("source_id:");
    expect(client.lastParams?.text).toContain("What have I learned about Kubernetes?");
  });

  it("shares the same degrade detection as askAboutSource (I-NC11)", async () => {
    const client = new FakeClient();
    client.script([
      { type: "tool_result", tool: "bash", id: "t1", input: { command: "retrieve.sh" }, output: "", error: "connection refused" },
      { type: "text_delta", text: "I think probably..." },
      { type: "done" },
    ]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutCorpus(client as any, "hi", "corpus-test");
    expect(result.degraded).toBe(true);
    expect(result.text).toContain("connection refused");
    expect(result.text).not.toContain("I think probably");
  });

  it("forwards the caller-supplied session key to chatSend (E-1)", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "a" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "first question", "corpus-unique-1");
    expect(client.lastParams?.sessionKey).toMatch(/^corpus-unique-1-\d+$/);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "second question", "corpus-unique-2");
    expect(client.lastParams?.sessionKey).toMatch(/^corpus-unique-2-\d+$/);
  });

  it("returns a pre-flight degrade when ckoRetrieve throws, without calling chatSend", async () => {
    mockCkoRetrieve.mockRejectedValueOnce(new CkoError("CKO unreachable"));
    const client = new FakeClient();

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutCorpus(client as any, "anything", "corpus-test");

    expect(result.degraded).toBe(true);
    expect(result.text).toContain("CKO unreachable");
    expect(client.lastParams).toBeNull();
  });

  it("embeds recent turns in the prompt and uses a per-turn session key (E-2, I-CR10)", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "Follow-up answer." }, { type: "done" }]);

    const recent = [
      { role: "user" as const, content: "What topics do my notes cover?" },
      { role: "assistant" as const, content: "Your notes cover Kubernetes and networking." },
    ];
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "Tell me more about Kubernetes", "corpus-e2", recent);

    expect(client.lastParams?.text).toContain("Recent conversation:");
    expect(client.lastParams?.text).toContain("What topics do my notes cover?");
    expect(client.lastParams?.text).toContain("Your notes cover Kubernetes and networking.");
    expect(client.lastParams?.text).toContain("Tell me more about Kubernetes");
    // Per-turn session key: base key + timestamp suffix
    expect(client.lastParams?.sessionKey).toMatch(/^corpus-e2-\d+$/);
    expect(client.lastParams?.sessionKey).not.toBe("corpus-e2");
  });
});

describe("sessionKeyForScope", () => {
  it("is stable regardless of input order (P11-4)", () => {
    expect(sessionKeyForScope(["b", "a"])).toBe(sessionKeyForScope(["a", "b"]));
  });

  it("differs for different sets", () => {
    expect(sessionKeyForScope(["a"])).not.toBe(sessionKeyForScope(["a", "b"]));
  });

  it("stays well under a filesystem filename limit for a large folder (observed live: 'file name too long')", () => {
    const manySourceIds = Array.from({ length: 200 }, (_, i) => `youtube_video_${i}_${"x".repeat(11)}`);
    const key = sessionKeyForScope(manySourceIds);
    // goclaw's session store uses this key verbatim as `${key}.jsonl` on disk
    // (session/store.go) -- 255 bytes is the common Linux filename limit.
    expect(key.length + ".jsonl".length).toBeLessThan(255);
  });
});

describe("askAboutScope", () => {
  it("short-circuits to 'nothing searchable' on an empty set without calling the model (F1-corollary)", async () => {
    const client = new FakeClient();
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutScope(client as any, [], "anything", "scope-test");

    expect(client.lastParams).toBeNull();
    expect(result.degraded).toBe(false);
    expect(result.text.toLowerCase()).toContain("nothing searchable");
  });

  it("grounds the question with every source_id in the set and instructs all three scripts", async () => {
    // Provide a passage so R1's escalation clause (which names all three scripts) is used.
    mockCkoRetrieve.mockResolvedValueOnce([
      { source_id: "src-a", chunk_index: 0, text: "Some passage.", timestamp: null, content_type: "transcript", frame_path: null },
    ]);
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "Across the folder..." }, { type: "done" }]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutScope(client as any, ["src-a", "src-b"], "What did I learn?", "scope-test");

    expect(client.lastParams?.text).toContain("src-a");
    expect(client.lastParams?.text).toContain("src-b");
    expect(client.lastParams?.text).toContain("retrieve.sh");
    expect(client.lastParams?.text).toContain("digest.sh");
    expect(client.lastParams?.text).toContain("reinspect.sh");
    expect(client.lastParams?.text).toContain("What did I learn?");
  });

  it("forwards the caller-supplied session key to chatSend (E-1)", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "a" }, { type: "done" }]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutScope(client as any, ["src-b", "src-a"], "q", "scope-unique-42");
    expect(client.lastParams?.sessionKey).toMatch(/^scope-unique-42-\d+$/);
  });

  it("shares the same degrade detection as askAboutSource/askAboutCorpus (I-NC11)", async () => {
    const client = new FakeClient();
    client.script([
      { type: "tool_result", tool: "bash", id: "t1", input: { command: "retrieve.sh" }, output: "", error: "connection refused" },
      { type: "text_delta", text: "I think probably..." },
      { type: "done" },
    ]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutScope(client as any, ["src-a"], "hi", "scope-test");
    expect(result.degraded).toBe(true);
    expect(result.text).toContain("connection refused");
    expect(result.text).not.toContain("I think probably");
  });

  it("is not degraded when a reinspect.sh call succeeds (all three scripts count toward grounding)", async () => {
    const client = new FakeClient();
    client.script([
      { type: "tool_result", tool: "bash", id: "t1", input: { command: "reinspect.sh src-a 01:23 what is shown" }, output: "a frame description" },
      { type: "text_delta", text: "Grounded via reinspect." },
      { type: "done" },
    ]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutScope(client as any, ["src-a"], "hi", "scope-test");
    expect(result).toEqual({ text: "Grounded via reinspect.", degraded: false });
  });

  it("passes source_ids to ckoRetrieve for scope pre-fetch", async () => {
    mockCkoRetrieve.mockResolvedValueOnce([
      { source_id: "src-a", chunk_index: 1, text: "Relevant content.", timestamp: null, content_type: "transcript", frame_path: null },
    ]);
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "Scoped answer." }, { type: "done" }]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutScope(client as any, ["src-a", "src-b"], "question", "scope-test");

    expect(mockCkoRetrieve).toHaveBeenCalledWith(
      "question",
      expect.objectContaining({ sourceIds: ["src-a", "src-b"] }),
    );
    expect(client.lastParams?.text).toContain("[source_id: src-a | chunk: 1]");
    expect(client.lastParams?.text).toContain("Relevant content.");
  });

  it("returns a pre-flight degrade when ckoRetrieve throws, without calling chatSend", async () => {
    mockCkoRetrieve.mockRejectedValueOnce(new CkoError("503 upstream"));
    const client = new FakeClient();

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutScope(client as any, ["src-a"], "hi", "scope-test");

    expect(result.degraded).toBe(true);
    expect(result.text).toContain("503 upstream");
    expect(client.lastParams).toBeNull();
  });
});

describe("DD-2-4/DD-2-5 decide-stage grounding", () => {
  const passages = [
    { source_id: "src-1", chunk_index: 4, text: "A Service selects pods by label.", extra: "dropped" },
  ] as unknown as CkoRetrieveResult[];
  const realPrefs = getEnginePrefs();
  const setPrefs = (p: Record<string, unknown>) =>
    mockPrefs.mockReturnValue({ ...realPrefs, claimVerifyEnabled: false, ...p });

  beforeEach(() => {
    mockCkoRetrieve.mockResolvedValue(passages);
  });
  afterEach(() => {
    mockPrefs.mockReset();
    mockPrefs.mockImplementation(() => ({ ...realPrefs }));
  });

  it("opted out (decideStageDisabled): chat.send carries no grounding field at all", async () => {
    setPrefs({ decideStageDisabled: true });
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "ok" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "note-1", "what is a service?");
    expect(client.lastParams && "grounding" in client.lastParams).toBe(false);
    expect(result.decisions).toBeUndefined();
  });

  it("default (on for every browser): grounding is sent, even if an old opt-in false is stored", async () => {
    setPrefs({ decideStageEnabled: false } as never); // the retired opt-in key is ignored
    const client = new FakeClient();
    client.script([{ type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutSource(client as any, "src-1", "note-1", "q");
    expect(client.lastParams?.grounding?.conversationKey).toBe("note-note-1");
  });

  it("grounding has the un-suffixed conversation key, scope, question and trimmed passages", async () => {
    setPrefs({});
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "ok" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutSource(client as any, "src-1", "note-1", "what is a service?");
    expect(client.lastParams?.sessionKey).toMatch(/^note-note-1-\d+$/);
    expect(client.lastParams?.grounding).toEqual({
      conversationKey: "note-note-1",
      scope: "note",
      question: "what is a service?",
      passages: [{ source_id: "src-1", chunk_index: 4, text: "A Service selects pods by label." }],
    });
  });

  it("corpus and scope chats send their own scope", async () => {
    setPrefs({});
    const client = new FakeClient();
    client.script([{ type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "q", "corpus-abc");
    expect(client.lastParams?.grounding?.scope).toBe("corpus");
    expect(client.lastParams?.grounding?.conversationKey).toBe("corpus-abc");
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutScope(client as any, ["src-1"], "q", "scope-xyz");
    expect(client.lastParams?.grounding?.scope).toBe("scope");
  });

  it("collects decision events (before the first token and before done) without changing the answer", async () => {
    setPrefs({});
    const d = (id: string) => ({
      id, kind: "choice" as const, answer: "x", probabilities: { x: 1 }, confidence: 1, calibrated: false,
      abstained: false, reason: null, backend: "logprob_readout", model_id: "m", latency_ms: 3,
    });
    const client = new FakeClient();
    client.script([
      { type: "decision", decisions: [d("intent")] },
      { type: "text_delta", text: "answer" },
      { type: "decision", decisions: [d("sufficient")] },
      { type: "done" },
    ]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "note-1", "what is a service?");
    expect(result.text).toBe("answer");
    expect(result.decisions?.map((x) => x.id)).toEqual(["intent", "sufficient"]);
  });
});

describe("DD-2-6 acting on decisions (OR-only widening)", () => {
  const dec = (id: string, answer: unknown, probabilities: Record<string, number> | null = null, abstained = false) => ({
    id, kind: "choice" as const, answer: answer as string, probabilities, confidence: 1, calibrated: false,
    abstained, reason: abstained ? "budget" : null, backend: "logprob_readout", model_id: "m", latency_ms: 1,
  });
  const realPrefs = getEnginePrefs();
  const passages = [{ source_id: "src-1", chunk_index: 0, text: "t" }] as unknown as CkoRetrieveResult[];
  const mockRun = vi.mocked(ckoRunReasoningCapability);
  const mockPoll = vi.mocked(ckoPollCapabilityRun);

  beforeEach(() => {
    mockPrefs.mockReturnValue({ ...realPrefs, claimVerifyEnabled: false });
    mockCkoRetrieve.mockResolvedValue(passages);
    mockRun.mockReset();
    mockRun.mockImplementation(async (name: string) => ({ run_id: name }) as never);
    mockPoll.mockReset();
    mockPoll.mockImplementation(async (runId: string) =>
      ({ state: "succeeded", output: { answer: `from ${runId}`, recommendation: `from ${runId}` } }) as never);
  });
  afterEach(() => {
    mockPrefs.mockReset();
    mockPrefs.mockImplementation(() => ({ ...realPrefs }));
  });

  it("helpers: only a non-abstained matching decision counts", () => {
    expect(decidedDiagnose(undefined)).toBe(false);
    expect(decidedDiagnose([dec("intent", "concept")])).toBe(false);
    expect(decidedDiagnose([dec("intent", "diagnose")])).toBe(true);
    expect(decidedDiagnose([dec("intent", "diagnose", null, true)])).toBe(false);
    expect(decidedInsufficient([dec("sufficient", false, { true: 0.2, false: 0.8 })])).toBe(true);
    expect(decidedInsufficient([dec("sufficient", true, { true: 0.3, false: 0.7 })])).toBe(false);
    expect(decidedInsufficient([dec("sufficient", false, { true: 0.1 }, true)])).toBe(false);
    expect(decidedInsufficient([dec("sufficient", false, null)])).toBe(false);
    expect(decidedInsufficient([dec("sufficient", "no", { yes: 0.1, no: 0.9 })])).toBe(true);
    expect(decidedInsufficient([dec("sufficient", "yes", { yes: 0.9, no: 0.1 })])).toBe(false);
  });

  it("intent=other (chit-chat) never triggers the sufficiency fallback", () => {
    const low = dec("sufficient", "no", { yes: 0.13, no: 0.87 });
    expect(decidedInsufficient([dec("intent", "other"), low])).toBe(false);
    expect(decidedInsufficient([dec("intent", "concept"), low])).toBe(true);
    // an abstained intent does not suppress it (no evidence it is chit-chat)
    expect(decidedInsufficient([dec("intent", "other", null, true), low])).toBe(true);
  });

  it("intent trigger is skipped when the passages are clearly sufficient (P(yes) >= 0.9)", () => {
    const diag = dec("intent", "diagnose");
    expect(decidedDiagnose([diag, dec("sufficient", "yes", { yes: 0.95, no: 0.05 })])).toBe(false);
    expect(decidedDiagnose([diag, dec("sufficient", "yes", { yes: 0.59, no: 0.41 })])).toBe(true);
    expect(decidedDiagnose([diag])).toBe(true); // no sufficiency decision -> keep the trigger
    expect(decidedDiagnose([diag, dec("sufficient", "yes", { yes: 0.95 }, true)])).toBe(true); // abstained
  });

  it("a fresh computed fix skips the parametric boxes; claim_verify still runs", async () => {
    mockPrefs.mockReturnValue({ ...realPrefs, claimVerifyEnabled: true });
    const fix = dec("computed_fix", true);
    expect(decidedComputedFix([fix])).toBe(true);
    expect(decidedComputedFix([dec("computed_fix", true, null, true)])).toBe(false);
    expect(decidedComputedFix([dec("intent", "diagnose")])).toBe(false);
    const client = new FakeClient();
    client.script([{ type: "decision", decisions: [dec("intent", "diagnose"), fix] }, { type: "text_delta", text: "a" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutSource(client as any, "src-1", "note-1", "why is my pod stuck? kubectl get pods\nx 0/1 Error");
    const ran = mockRun.mock.calls.map((c) => c[0]);
    expect(ran).toContain("claim_verify");
    expect(ran).not.toContain("synthesize_with_knowledge");
    expect(ran).not.toContain("general_reference");
  });

  it("chit-chat skips claim_verify; other intents keep it", async () => {
    mockPrefs.mockReturnValue({ ...realPrefs, claimVerifyEnabled: true });
    expect(decidedChitChat([dec("intent", "other")])).toBe(true);
    expect(decidedChitChat([dec("intent", "concept")])).toBe(false);
    const client = new FakeClient();
    client.script([{ type: "decision", decisions: [dec("intent", "other")] }, { type: "text_delta", text: "hello" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "hi", "corpus-1");
    expect(mockRun.mock.calls.map((c) => c[0])).not.toContain("claim_verify");
    client.script([{ type: "decision", decisions: [dec("intent", "concept")] }, { type: "text_delta", text: "a" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "what is a pod?", "corpus-1");
    expect(mockRun.mock.calls.map((c) => c[0])).toContain("claim_verify");
  });

  it("Q-7 A'': claim_verify also sees the learner's message on diagnose turns only", async () => {
    expect(verificationPassages("q", passages, [dec("intent", "concept")])).toEqual(passages);
    expect(verificationPassages("q", passages, [dec("intent", "check")])).toEqual(passages);
    expect(verificationPassages("q", passages, [dec("intent", "diagnose", null, true)])).toEqual(passages);
    const v = verificationPassages("my output", passages, [dec("intent", "diagnose")]);
    expect(v).toHaveLength(2);
    expect(v[1]).toMatchObject({ source_id: "learner-message", text: "my output" });

    mockPrefs.mockReturnValue({ ...realPrefs, claimVerifyEnabled: true });
    const client = new FakeClient();
    client.script([{ type: "decision", decisions: [dec("intent", "diagnose")] }, { type: "text_delta", text: "a" },
      { type: "decision", decisions: [dec("sufficient", "yes", { yes: 0.95 })] }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutSource(client as any, "src-1", "note-1", "kubectl get pods\nx 0/1 Error");
    const cv = mockRun.mock.calls.find((c) => c[0] === "claim_verify");
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const sent = (cv?.[1] as any).passages as CkoRetrieveResult[];
    expect(sent.map((p) => p.source_id)).toEqual(["src-1", "learner-message"]);
  });

  it("pasted material counts as evidence whatever the intent; a one-line self-check never does", () => {
    const yaml = "i applied these:\napiVersion: v1\nkind: Pod\nmetadata:\n  name: myapp-pod";
    expect(hasPastedMaterial(yaml)).toBe(true);
    expect(hasPastedMaterial("NAME   READY   STATUS\nweb-0  0/1  Error\nx  1/1  Running")).toBe(true);
    expect(hasPastedMaterial("quick check: the NodePort range is 30001-31767, right?")).toBe(false);
    expect(hasPastedMaterial("what is a pod?\nand a service?")).toBe(false);
    expect(verificationPassages(yaml, passages, [dec("intent", "check")])).toHaveLength(2);
    expect(verificationPassages("the range is 30001-31767, right?", passages, [dec("intent", "check")])).toEqual(passages);
  });

  it("kill switches turn each widening off", () => {
    mockPrefs.mockReturnValue({ ...realPrefs, troubleshootingDecideEnabled: false, sufficiencyDecideEnabled: false,
      chitChatSkipClaimVerifyEnabled: false });
    expect(decidedDiagnose([dec("intent", "diagnose")])).toBe(false);
    expect(decidedChitChat([dec("intent", "other")])).toBe(false);
    expect(decidedInsufficient([dec("sufficient", false, { true: 0.1 })])).toBe(false);
  });

  it("intent=diagnose adds the synthesize_with_knowledge blend the regex would miss", async () => {
    const client = new FakeClient();
    client.script([{ type: "decision", decisions: [dec("intent", "diagnose")] }, { type: "text_delta", text: "a" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const r = await askAboutCorpus(client as any, "got nothing back from my service", "corpus-1");
    expect(mockRun.mock.calls.map((c) => c[0])).toEqual(["synthesize_with_knowledge"]);
    expect(r.synthesized).toBeDefined();
    expect(r.generalReference).toBeUndefined();
  });

  it("P(sufficient) < 0.3 attaches general_reference even though passages came back", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "a" }, { type: "decision", decisions: [dec("sufficient", false, { true: 0.1, false: 0.9 })] }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const r = await askAboutSource(client as any, "src-1", "note-1", "what is a pod?");
    expect(mockRun.mock.calls.map((c) => c[0])).toEqual(["general_reference"]);
    expect(r.generalReference?.answer).toBe("from general_reference");
  });

  it("no decisions -> exactly today's behaviour (no extra capability)", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "a" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutScope(client as any, ["src-1"], "what is a pod?", "scope-1");
    expect(mockRun).not.toHaveBeenCalled();
  });

  it("diagnose + insufficient runs only the blend (it already includes general knowledge)", async () => {
    const client = new FakeClient();
    client.script([
      { type: "decision", decisions: [dec("intent", "diagnose")] },
      { type: "text_delta", text: "a" },
      { type: "decision", decisions: [dec("sufficient", false, { true: 0.05 })] },
      { type: "done" },
    ]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutSource(client as any, "src-1", "note-1", "it returns nothing");
    expect(mockRun.mock.calls.map((c) => c[0])).toEqual(["synthesize_with_knowledge"]);
  });
});


describe("whole-source context (ADR-RS2)", () => {
  const chunk = (i: number, ts: string, text: string): CkoDigestChunk => ({
    timestamp: ts, content_type: "transcript", text, frame_path: null, chunk_index: i,
  });

  it("compactChunk keeps one stamp and drops the title line", () => {
    expect(compactChunk("# Day 1 — part 1\n\n[00:59] say this\n[01:02] one node")).toBe("[00:59] say this one node");
    expect(compactChunk("plain text without stamps")).toBe("plain text without stamps");
  });

  it("orders source, then history, then question", () => {
    const t = r1WholeSourceQuestion("s", "BODY", "Recent conversation:\n\nUser: a\n\n---\n\n", "q?");
    expect(t.indexOf("BODY")).toBeLessThan(t.indexOf("Recent conversation:"));
    expect(t.indexOf("Recent conversation:")).toBeLessThan(t.indexOf("Question: q?"));
    expect(t).toContain("COMPLETE source");
    expect(t).not.toContain("digest.sh");
  });

  it("cappedHistory keeps the newest turns that fit", () => {
    const big = { role: "assistant" as const, content: "x".repeat(4000) };
    const small = { role: "user" as const, content: "latest" };
    expect(cappedHistory([big, big, small])).toEqual([big, small]);
    expect(cappedHistory([{ role: "user", content: "y".repeat(9000) }])).toEqual([]);
  });

  it("citedChunks maps stamps to the chunk containing them, ignoring others", () => {
    const chunks = [chunk(1, "[00:00]", "a"), chunk(2, "[01:00]", "b"), chunk(3, "[02:00]", "c")];
    const got = citedChunks("see [01:30] and [01:45] and [00:10]", "s", chunks);
    expect(got.map((c) => c.chunk_index).sort()).toEqual([1, 2]);
    expect(citedChunks("no citations", "s", chunks)).toEqual([]);
    const withSlide = [...chunks, { ...chunk(9, "[01:20]", "slide"), content_type: "visual" }];
    expect(citedChunks("at [01:30]", "s", withSlide).map((c) => c.chunk_index).sort()).toEqual([2, 9]);
  });
});


describe("learner-text budget (Day 35 sim: a normal log paste overflowed the context)", () => {
  const logLine = (i: number, kind: string) =>
    `E1205 17:${String(10 + i).padStart(2, "0")}:58.066181       1 checker.go:108] "Cache consistency check failed" ` +
    `group="" resource="${kind}" resourceVersion="${402189 + i * 97}" etcdDigest="abb884b86c5b${i}b7f" cacheDigest="6bfe1250a110a${i}b0"`;
  const log = Array.from({ length: 60 }, (_, i) => logLine(i, ["pods", "deployments", "leases"][i % 3])).join("\n");

  it("leaves an ordinary paste byte-identical", () => {
    const yaml = ["apiVersion: v1", "kind: Service", "spec:", "  ports:",
      ...Array.from({ length: 40 }, (_, i) => `  - nodePort: ${30001 + i}`)].join("\n");
    expect(prepareLearnerText(yaml)).toEqual({ text: yaml, collapsedLines: 0, omittedLines: 0 });
  });

  it("collapses long lines that differ only in numbers/ids, keeping the first of each with a count", () => {
    const { text, collapsed } = collapseRepeatedLines(log);
    expect(text.split("\n")).toHaveLength(3);
    expect(collapsed).toBe(57);
    expect(text).toContain('resource="pods"');
    expect(text).toContain("19 more lines like this one");
  });

  it("never collapses short lines, even when they repeat with different numbers", () => {
    const ports = Array.from({ length: 10 }, (_, i) => `    nodePort: ${30001 + i}`).join("\n");
    expect(collapseRepeatedLines(ports).text).toBe(ports);
  });

  it("caps an oversized paste to head + tail + error lines, marking every cut", () => {
    const lines = Array.from({ length: 4000 }, (_, i) => `line ${i} some ordinary output text here ${i * 7}`);
    lines[2000] = "Error: the deciding line in the middle";
    const { text, omitted } = capLearnerText(lines.join("\n"), 2_000);
    expect(estimatePasteTokens(text)).toBeLessThan(2_000 * 1.1);
    expect(text.split("\n")[1].startsWith("line 0 ")).toBe(true);
    expect(text.endsWith(`${3999 * 7}`)).toBe(true);
    expect(text).toContain("Error: the deciding line in the middle");
    expect(text).toContain("KnowledgeOS omitted");
    expect(omitted).toBeGreaterThan(3000);
  });

  it("keeps the one row of a big table that stands out, and says lines were left out", () => {
    const names = "abcdefghijklmnopqrstuvwxyz";
    const rows = ["NAMESPACE  NAME  READY  STATUS  RESTARTS  AGE"];
    for (let i = 0; i < 400; i++)
      rows.push(`default  web-${names[i % 26]}${names[(i * 7) % 26]}${names[(i * 3) % 26]}x${names[(i * 11) % 26]}  1/1  Running  0  ${i % 30}d`);
    rows[200] = "default  payments-ktzfp  0/1  ErrImagePull  0  3m";
    expect(anomalousRows(rows)).toContain(200);
    const { text } = capLearnerText(rows.join("\n"), 1_000);
    expect(text).toContain("payments-ktzfp  0/1  ErrImagePull");
    expect(text.startsWith("[KnowledgeOS: this message was too long")).toBe(true);
  });

  it("finds nothing anomalous in a uniform table or in prose", () => {
    const rows = Array.from({ length: 50 }, (_, i) => `ns  pod-${i}abc  1/1  Running  0  5d`);
    expect(anomalousRows(rows)).toEqual([]);
    expect(anomalousRows(["just some prose here", "and more"])).toEqual([]);
  });

  it("prepareLearnerText collapses, then caps, and reports both", () => {
    const big = Array.from({ length: 3000 }, (_, i) => `row ${i} ${"x".repeat(i % 7)} value=${i}`).join("\n");
    const p = prepareLearnerText(big);
    expect(estimatePasteTokens(p.text)).toBeLessThan(PASTE_MAX_TOKENS * 1.1);
    expect(p.omittedLines).toBeGreaterThan(0);
  });

  it("recognises llama-server's overflow error and nothing else", () => {
    expect(isContextOverflow(new Error("error, Context size has been exceeded."))).toBe(true);
    expect(isContextOverflow(new Error("socket closed"))).toBe(false);
  });

  it("whole source is dropped for passages when source + paste no longer fit", () => {
    expect(wholeSourceFits("b".repeat(40_000), "q", [])).toBe(true);
    expect(wholeSourceFits("b".repeat(40_000), "x".repeat(20_000), [])).toBe(false);
  });

  it("retries once with less material on a context overflow, then answers", async () => {
    const client = new FakeClient();
    let calls = 0;
    client.chatSend = (params: ChatSendParams, onEvent: (ev: ChatEvent) => void) => {
      calls++;
      client.lastParams = params;
      if (calls === 1) onEvent({ type: "error", message: "error, Context size has been exceeded." } as ChatEvent);
      else { onEvent({ type: "text_delta", text: "ok" } as ChatEvent); onEvent({ type: "done" } as ChatEvent); }
      return 1;
    };
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const r = await askAboutCorpus(client as any, log, "corpus-retry");
    expect(calls).toBe(2);
    expect(r.text).toBe("ok");
    expect(r.learnerTextTrimmed?.collapsedLines).toBe(57);
  });

  it("gives a plain 'too long' message when the retry overflows too", async () => {
    const client = new FakeClient();
    client.script([{ type: "error", message: "error, Context size has been exceeded." } as ChatEvent]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const r = await askAboutCorpus(client as any, "q", "corpus-retry-2");
    expect(r.text).toBe(TOO_LONG_TEXT);
    expect(r.degraded).toBe(true);
  });

  it("does not retry on other errors", async () => {
    const client = new FakeClient();
    client.script([{ type: "error", message: "boom" } as ChatEvent]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await expect(askAboutCorpus(client as any, "q", "corpus-retry-3")).rejects.toThrow("boom");
  });
});

describe("whole-source template keeps the instructor's screen apart from the learner's (Day 35)", () => {
  it("labels the source as the instructor's and limits Your setup to the learner's own text", () => {
    const t = r1WholeSourceQuestion("s", "Master-->k get po\nNo resources found", "", "my output");
    expect(t).toContain("INSTRUCTOR'S video");
    expect(t).toContain('Write to the learner directly as "you"');
    expect(t).toContain("Quote only from those under **Your setup:**");
    expect(t.indexOf("</source>")).toBeLessThan(t.indexOf("Quote only from those"));
    expect(t.indexOf("Quote only from those")).toBeLessThan(t.indexOf("Question: my output"));
  });
});

describe("library-chat source anchor (Day 35: bare-question retrieval found Day 8, not Day 35)", () => {
  const sources = [
    { sourceId: "R2wuFCYgnm4", title: "Day 35/40 - Kubernetes ETCD Backup And Restore Explained" },
    { sourceId: "aaaaaaaaaaa", title: "Day 3/40 - Multi Stage Docker Build" },
    { sourceId: "IL448T6r8H4", title: "CKA Question 15 - Troubleshooting: kube-apiserver Down?" },
    { sourceId: "pdfb-1", title: "Certified Kubernetes Administrator (CKA) Study Guide" },
  ];
  afterEach(() => clearCorpusAnchors());

  it("finds a lesson named by its series label + number, in prose or a URL", () => {
    expect(namedSources("https://github.com/x/CKA-2024/blob/main/Resources/Day35/task.md", sources)).toEqual(["R2wuFCYgnm4"]);
    expect(namedSources("in day 35 step 13 my deployment", sources)).toEqual(["R2wuFCYgnm4"]);
    expect(namedSources("question 15 says the apiserver is down", sources)).toEqual(["IL448T6r8H4"]);
    expect(namedSources("see https://youtu.be/R2wuFCYgnm4", sources)).toEqual(["R2wuFCYgnm4"]);
  });

  it("does not match other numbers or words that merely contain the label", () => {
    expect(namedSources("Day 3 build failed", sources)).toEqual(["aaaaaaaaaaa"]);
    expect(namedSources("today 35 pods are missing", sources)).toEqual([]);
    expect(namedSources("Day 350 of my streak", sources)).toEqual([]);
    expect(namedSources("no lesson here", sources)).toEqual([]);
  });

  it("sticks for the session, is recovered from history, and moves when another lesson is named", () => {
    expect(corpusAnchor("k1", "Resources/Day35/task.md step 13", [], sources)).toEqual(["R2wuFCYgnm4"]);
    expect(corpusAnchor("k1", "kubectl get pods -> No resources found", [], sources)).toEqual(["R2wuFCYgnm4"]);
    expect(corpusAnchor("k2", "no name", [{ role: "user", content: "about day 35" }], sources)).toEqual(["R2wuFCYgnm4"]);
    expect(corpusAnchor("k1", "now question 15", [], sources)).toEqual(["IL448T6r8H4"]);
    expect(corpusAnchor("k3", "anything", [], [])).toEqual([]);
  });

  it("anchored retrieval takes the named lesson first, then the wider library, in the prompt", async () => {
    const hit = (id: string, i: number): CkoRetrieveResult =>
      ({ source_id: id, timestamp: null, content_type: "transcript", text: `${id}-${i}`, frame_path: null, chunk_index: i });
    mockCkoRetrieve.mockImplementation(async (_q, opts) =>
      opts?.sourceIds ? [hit("R2wuFCYgnm4", 25), hit("R2wuFCYgnm4", 22)] : [hit("oe2zjRb51F0", 18), hit("R2wuFCYgnm4", 25)]);
    const client = new FakeClient();
    client.script([{ type: "done" } as ChatEvent]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "Resources/Day35/task.md step 13", "corpus-anchor", [], undefined, sources);
    const text = client.lastParams!.text;
    expect(text).toContain('name "Day 35/40 - Kubernetes ETCD Backup And Restore Explained"');
    expect(text.indexOf("R2wuFCYgnm4-25")).toBeLessThan(text.indexOf("oe2zjRb51F0-18"));
    expect(text.match(/R2wuFCYgnm4-25/g)).toHaveLength(1);
  });
});

describe("paste-only ask (Day 48 sim t04: a bare paste got a recap of the video)", () => {
  const t04 =
    "on the master typha is listening:\nroot@ip-10-0-1-10:~# ss -lntp | grep ':5473'\n" +
    "LISTEN 0      4096               *:5473             *:*    users:((\"calico\",pid=3339,fd=7))\n\n" +
    "i ran tcpdump on the master while running nc from worker 2:\n0 packets captured\n" +
    "root@ip-10-0-1-10:~# nc -zv -w 3 127.0.0.1 5473\nConnection to 127.0.0.1 5473 port [tcp/*] succeeded!";

  it("fires on pasted output whose own words ask nothing", () => {
    expect(isPasteOnly(t04)).toBe(true);
    expect(isPasteOnly("after adding 5473:\n\nnc: connect to 10.0.1.11 port 30082 (tcp) timed out")).toBe(true);
  });

  it("never fires on a request, with or without a question mark", () => {
    expect(isPasteOnly("can you tell me the purpose for each step:\n# Step 1\nkubectl apply -f app.yaml")).toBe(false);
    expect(isPasteOnly("why is this failing\nnc: connect to 10.0.1.11 port 5473 (tcp) timed out")).toBe(false);
    expect(isPasteOnly("tell me all 3 resources to be edited")).toBe(false);
    expect(isPasteOnly("i added 179 to the security group")).toBe(false); // prose only, no output
  });

  it("appends the ask only when the flag is on", () => {
    const base = getEnginePrefs();
    mockPrefs.mockReturnValue({ ...base, pasteOnlyAskEnabled: false });
    expect(withPasteOnlyAsk(t04)).toBe(t04);
    mockPrefs.mockReturnValue({ ...base, pasteOnlyAskEnabled: true });
    expect(withPasteOnlyAsk(t04)).toBe(`${t04}\n\n${PASTE_ONLY_ASK}`);
    expect(withPasteOnlyAsk("what does 0 packets mean?\n0 packets captured")).toBe("what does 0 packets mean?\n0 packets captured");
    mockPrefs.mockReset();
    mockPrefs.mockImplementation(() => ({ ...base }));
  });
});

describe("card agreement check: labels a differing card, never hides one (ADR-DD7)", () => {
  const realPrefs = getEnginePrefs();
  const passages = [{ source_id: "src-1", chunk_index: 0, text: "t" }] as unknown as CkoRetrieveResult[];
  const mockRun = vi.mocked(ckoRunReasoningCapability);
  const mockPoll = vi.mocked(ckoPollCapabilityRun);
  const mockDecide = vi.mocked(ckoDecide);
  const verdict = (different: number, abstained = false) =>
    [{ id: "answers_agree", answer: different >= 0.5 ? "different" : "same", probabilities: { same: 1 - different, different }, abstained }];
  async function ask() {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "main answer" }, { type: "done" }]);
    // a how-to question: the regex trigger attaches synthesize_with_knowledge
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    return askAboutCorpus(client as any, "how do I expose my deployment?", "corpus-1");
  }
  beforeEach(() => {
    mockPrefs.mockReturnValue({ ...realPrefs, claimVerifyEnabled: false });
    mockCkoRetrieve.mockResolvedValue(passages);
    mockRun.mockReset();
    mockRun.mockImplementation(async (name: string) => ({ run_id: name }) as never);
    mockPoll.mockReset();
    mockPoll.mockImplementation(async (runId: string) =>
      ({ state: "succeeded", output: { answer: `from ${runId}`, recommendation: `from ${runId}` } }) as never);
    mockDecide.mockReset();
  });
  afterEach(() => {
    mockPrefs.mockReset();
    mockPrefs.mockImplementation(() => ({ ...realPrefs }));
  });

  it("same -> the card is kept, unlabelled (an uncalibrated decision may not hide it)", async () => {
    mockDecide.mockResolvedValue(verdict(0.02) as never);
    const r = await ask();
    expect(mockRun.mock.calls.map((c) => c[0])).toEqual(["synthesize_with_knowledge"]);
    expect(r.synthesized).toMatchObject({ recommendation: "from synthesize_with_knowledge" });
    expect(r.synthesized?.differs).toBeUndefined();
    const [state, questions] = mockDecide.mock.calls[0];
    expect(state).toContain("First answer:\nmain answer");
    expect(state).toContain("Second answer:\nfrom synthesize_with_knowledge");
    expect(questions[0].id).toBe("answers_agree");
  });

  it("different -> the card is kept and marked differs", async () => {
    mockDecide.mockResolvedValue(verdict(0.97) as never);
    const r = await ask();
    expect(r.synthesized?.differs).toBe(true);
  });

  it("a failed or abstained check keeps the card exactly as before", async () => {
    mockDecide.mockRejectedValue(new Error("down"));
    expect((await ask()).synthesized).toMatchObject({ recommendation: "from synthesize_with_knowledge" });
    expect((await ask()).synthesized?.differs).toBeUndefined();
    mockDecide.mockResolvedValue(verdict(0.9, true) as never);
    expect((await ask()).synthesized?.differs).toBeUndefined();
  });

  it("pref off -> no check, every card shown", async () => {
    mockPrefs.mockReturnValue({ ...realPrefs, claimVerifyEnabled: false, cardAgreementCheckEnabled: false });
    const r = await ask();
    expect(mockDecide).not.toHaveBeenCalled();
    expect(r.synthesized).toBeDefined();
  });

  it("the zero-coverage general_reference answer is never gated (it is the answer, not a second one)", async () => {
    mockCkoRetrieve.mockResolvedValue([]);
    mockDecide.mockResolvedValue(verdict(0.0) as never);
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "x" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const r = await askAboutCorpus(client as any, "what is a pod?", "corpus-1");
    expect(mockDecide).not.toHaveBeenCalled();
    expect(r.generalReference).toBeDefined();
  });
});

describe("declared decisions: relevance before framing (same_tech)", () => {
  const realPrefs = getEnginePrefs();
  const passages = [{ source_id: "src-1", chunk_index: 0, text: "# Day 9 - Services\nClusterIP..." }] as unknown as CkoRetrieveResult[];
  const mockDecide = vi.mocked(ckoDecide);
  const mockDecl = vi.mocked(ckoDecisionDeclaration);
  const decl = {
    id: "same_tech", state_template: "question_plus_passage_openings",
    question: { id: "same_tech", kind: "choice" as const, text: "Q?", options: [{ key: "same", text: "s" }, { key: "different", text: "d" }] },
    zones: { act: { action: "general_knowledge_only", notice: "not covered" }, gather: { action: "notice", notice: "may not cover" }, skip: { action: "none" } },
  };
  async function ask(question = "how do I redirect http to https in nginx?") {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "answer" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const r = await askAboutCorpus(client as any, question, "corpus-1");
    return { r, sent: client.lastParams };
  }
  beforeEach(() => {
    mockPrefs.mockReturnValue({ ...realPrefs, claimVerifyEnabled: false, generalReferenceFallbackEnabled: false });
    mockCkoRetrieve.mockResolvedValue(passages);
    mockDecl.mockReset(); mockDecl.mockResolvedValue(decl as never);
    mockDecide.mockReset();
  });
  afterEach(() => { mockPrefs.mockReset(); mockPrefs.mockImplementation(() => ({ ...realPrefs })); });

  it("sends the declared question over the named state template", async () => {
    mockDecide.mockResolvedValue([{ id: "same_tech", zone: "skip" }] as never);
    await ask();
    const [state, questions, caller] = mockDecide.mock.calls[0];
    expect(questions).toEqual([decl.question]);
    expect(caller).toBe("decision:same_tech");
    expect(state).toBe("Learner's latest message:\nhow do I redirect http to https in nginx?\n\nRetrieved passages (title and opening):\n[1] # Day 9 - Services ClusterIP...");
  });

  it("gather -> passages kept, the declared notice attached", async () => {
    mockDecide.mockResolvedValue([{ id: "same_tech", zone: "gather" }] as never);
    const { r, sent } = await ask();
    expect(r.decisionNotice).toBe("may not cover");
    expect(JSON.stringify(sent)).toContain("ClusterIP");
  });

  it("act -> passages dropped (zero-coverage path) and the act notice attached", async () => {
    mockDecide.mockResolvedValue([{ id: "same_tech", zone: "act" }] as never);
    const { r, sent } = await ask();
    expect(r.decisionNotice).toBe("not covered");
    expect(JSON.stringify(sent)).not.toContain("ClusterIP");
  });

  it("no zone (no policy / uncalibrated), abstained or failure -> exactly today's turn", async () => {
    for (const reply of [[{ id: "same_tech", zone: null }], [{ id: "same_tech", zone: "act", abstained: true }]]) {
      mockDecide.mockResolvedValue(reply as never);
      const { r, sent } = await ask();
      expect(r.decisionNotice).toBeUndefined();
      expect(JSON.stringify(sent)).toContain("ClusterIP");
    }
    mockDecide.mockRejectedValue(new Error("down"));
    expect((await ask()).r.decisionNotice).toBeUndefined();
    mockDecl.mockRejectedValue(new Error("404"));
    expect((await ask()).r.decisionNotice).toBeUndefined();
  });

  it("an unknown state template is ignored, and the pref turns the engine off", async () => {
    mockDecl.mockResolvedValue({ ...decl, state_template: "no_such_template" } as never);
    mockDecide.mockResolvedValue([{ id: "same_tech", zone: "act" }] as never);
    expect((await ask()).r.decisionNotice).toBeUndefined();
    expect(mockDecide).not.toHaveBeenCalled();
    mockDecl.mockResolvedValue(decl as never);
    mockPrefs.mockReturnValue({ ...realPrefs, claimVerifyEnabled: false, generalReferenceFallbackEnabled: false, declaredDecisionsEnabled: false });
    expect((await ask()).r.decisionNotice).toBeUndefined();
    expect(mockDecide).not.toHaveBeenCalled();
  });

  it("a message that names a lesson (anchored retrieval) is not re-judged", async () => {
    mockDecide.mockResolvedValue([{ id: "same_tech", zone: "act" }] as never);
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "a" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const r = await askAboutCorpus(client as any, "in Day 9, explain ClusterIP", "corpus-1", [], undefined,
      [{ sourceId: "src-1", title: "Day 9/40 - Kubernetes Services" }]);
    expect(r.decisionNotice).toBeUndefined();
  });
});
