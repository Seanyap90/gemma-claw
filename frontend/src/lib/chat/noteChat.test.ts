import { describe, expect, it } from "vitest";
import type { ChatEvent, ChatSendParams } from "./goclawClient";
import { askAboutCorpus, askAboutSource, CORPUS_SESSION_KEY, sessionKeyForNote } from "./noteChat";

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

    expect(client.lastParams?.sessionKey).toBe("note-note-1");
    expect(client.lastParams?.text).toContain("src-123");
    expect(client.lastParams?.text).toContain("What happens at 2:00?");
  });

  it("returns the accumulated text and streams it via onToken", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "Hello " }, { type: "text_delta", text: "world." }, { type: "done" }]);
    const chunks: string[] = [];

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const result = await askAboutSource(client as any, "src-1", "n1", "hi", (d) => chunks.push(d));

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
});

describe("askAboutCorpus", () => {
  it("grounds with no source_id and uses the single shared corpus session", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "Across your library..." }, { type: "done" }]);

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "What have I learned about Kubernetes?");

    expect(client.lastParams?.sessionKey).toBe(CORPUS_SESSION_KEY);
    expect(client.lastParams?.sessionKey).not.toMatch(/^note-/);
    expect(client.lastParams?.text).not.toContain("source_id:");
    expect(client.lastParams?.text).toContain("NO source_id argument");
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
    const result = await askAboutCorpus(client as any, "hi");
    expect(result.degraded).toBe(true);
    expect(result.text).toContain("connection refused");
    expect(result.text).not.toContain("I think probably");
  });

  it("every corpus-scoped question uses the same session key, unlike per-note sessions", async () => {
    const client = new FakeClient();
    client.script([{ type: "text_delta", text: "a" }, { type: "done" }]);
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "first question");
    const first = client.lastParams?.sessionKey;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    await askAboutCorpus(client as any, "second question");
    expect(client.lastParams?.sessionKey).toBe(first);
  });
});
