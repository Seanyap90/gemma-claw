import { describe, expect, it, vi } from "vitest";
import { consumeEventStream } from "./jobStream";

interface TestEvent {
  phase: string;
  message?: string;
}

function sseResponse(frames: string[]): Response {
  const encoder = new TextEncoder();
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const frame of frames) controller.enqueue(encoder.encode(frame));
      controller.close();
    },
  });
  return new Response(stream, { status: 200 });
}

describe("consumeEventStream", () => {
  it("parses newline-delimited data: frames and forwards each event", async () => {
    const events: TestEvent[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse([
          'data: {"phase":"installing"}\n\n',
          'data: {"phase":"pulling","message":"model"}\n\n',
          'data: {"phase":"done"}\n\n',
        ]),
      ),
    );

    const terminal = await consumeEventStream<TestEvent>(
      "/api/job",
      (e) => e.phase === "done" || e.phase === "error",
      (e) => events.push(e),
    );

    expect(terminal).toBe(true);
    expect(events).toEqual([
      { phase: "installing" },
      { phase: "pulling", message: "model" },
      { phase: "done" },
    ]);
    vi.unstubAllGlobals();
  });

  it("stops reading as soon as a terminal event arrives, ignoring anything after", async () => {
    const events: TestEvent[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        sseResponse(['data: {"phase":"error","message":"boom"}\n\n', 'data: {"phase":"done"}\n\n']),
      ),
    );

    const terminal = await consumeEventStream<TestEvent>(
      "/api/job",
      (e) => e.phase === "done" || e.phase === "error",
      (e) => events.push(e),
    );

    expect(terminal).toBe(true);
    expect(events).toEqual([{ phase: "error", message: "boom" }]);
    vi.unstubAllGlobals();
  });

  it("resolves false when the stream ends with no terminal event", async () => {
    const events: TestEvent[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(sseResponse(['data: {"phase":"installing"}\n\n'])),
    );

    const terminal = await consumeEventStream<TestEvent>(
      "/api/job",
      (e) => e.phase === "done" || e.phase === "error",
      (e) => events.push(e),
    );

    expect(terminal).toBe(false);
    expect(events).toEqual([{ phase: "installing" }]);
    vi.unstubAllGlobals();
  });

  it("throws when the endpoint responds without a body", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(null, { status: 404 })));

    await expect(
      consumeEventStream<TestEvent>(
        "/api/job",
        (e) => e.phase === "done",
        () => {},
      ),
    ).rejects.toThrow(/unavailable/i);
    vi.unstubAllGlobals();
  });
});
