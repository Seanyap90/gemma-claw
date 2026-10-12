import { describe, expect, it, vi, beforeEach } from "vitest";
import type { ChatEvent, ChatSendParams } from "./goclawClient";
import {
  askAboutCorpus,
  askAboutScope,
  askAboutSource,
  dominantSourceId,
  wantsTroubleshooting,
  sessionKeyForNote,
  sessionKeyForScope,
} from "./noteChat";
import type { CkoRetrieveResult } from "../cko/client";
import { ckoRetrieve, CkoError } from "../cko/client";

/* Mock ckoRetrieve so tests don't make real HTTP calls. CkoError is kept real
   (re-exported from the mock factory) so instanceof checks in noteChat work. */
vi.mock("../cko/client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../cko/client")>();
  return { ...actual, ckoRetrieve: vi.fn().mockResolvedValue([]) };
});

const mockCkoRetrieve = vi.mocked(ckoRetrieve);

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
