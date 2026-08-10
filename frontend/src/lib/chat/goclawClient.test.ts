import { describe, expect, it, vi } from "vitest";
import { GoclawClient, type MinimalSocket } from "./goclawClient";

class FakeSocket implements MinimalSocket {
  sent: unknown[] = [];
  closed = false;
  private listeners: Record<string, ((arg?: unknown) => void)[]> = {
    open: [],
    message: [],
    close: [],
    error: [],
  };

  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close() {
    this.closed = true;
    this.listeners.close.forEach((cb) => cb());
  }
  addEventListener(type: string, cb: (arg?: { data: string }) => void) {
    this.listeners[type].push(cb as (arg?: unknown) => void);
  }

  open() {
    this.listeners.open.forEach((cb) => cb());
  }
  message(data: unknown) {
    this.listeners.message.forEach((cb) => cb({ data: JSON.stringify(data) }));
  }
}

function makeClient() {
  const socket = new FakeSocket();
  const client = new GoclawClient("/agent", () => socket);
  return { socket, client };
}

describe("GoclawClient connect", () => {
  it("resolves once the socket opens", async () => {
    const { socket, client } = makeClient();
    const p = client.connect();
    socket.open();
    await expect(p).resolves.toBeUndefined();
  });

  /* Regression: the proxy (vite.config.ts's GOCLAW_PREFIX) strips only the
     "/agent" prefix and forwards whatever follows -- it does not know
     goclaw's route is "/ws" and append it. A default of plain "/agent"
     silently hit goclaw's "/" route (a 302 to /chat, not a WS upgrade) and
     only surfaced as a connect timeout against a live server; a socket-level
     unit test can't catch a wrong URL if the fake takes any URL, so this
     pins the literal default instead. */
  it("connects to /agent/ws by default, not /agent", () => {
    const urls: string[] = [];
    const client = new GoclawClient(undefined, (url) => {
      urls.push(url);
      return new FakeSocket();
    });
    void client.connect();
    expect(urls).toEqual(["/agent/ws"]);
  });
});

describe("GoclawClient single-response calls", () => {
  it("correlates a response to its request by id", async () => {
    const { socket, client } = makeClient();
    const connected = client.connect();
    socket.open();
    await connected;

    const p = client.sessionNew("default", "test");
    expect(socket.sent).toEqual([
      { jsonrpc: "2.0", method: "session.new", params: { agentId: "default", name: "test" }, id: 1 },
    ]);
    socket.message({ jsonrpc: "2.0", result: { sessionKey: "ws_test" }, id: 1 });
    await expect(p).resolves.toEqual({ sessionKey: "ws_test" });
  });

  it("rejects on a JSON-RPC error", async () => {
    const { socket, client } = makeClient();
    const connected = client.connect();
    socket.open();
    await connected;

    const p = client.sessionSwitch("");
    socket.message({ jsonrpc: "2.0", error: { code: -32602, message: "Invalid params" }, id: 1 });
    await expect(p).rejects.toThrow("Invalid params");
  });

  it("ignores a message whose id is null (e.g. a rate-limit error)", async () => {
    const { socket, client } = makeClient();
    const connected = client.connect();
    socket.open();
    await connected;

    const onEvent = vi.fn();
    client.chatSend({ text: "hi" }, onEvent);
    socket.message({ jsonrpc: "2.0", error: { code: -32000, message: "rate limit exceeded" }, id: null });
    expect(onEvent).not.toHaveBeenCalled();
  });
});

describe("GoclawClient chat.send streaming", () => {
  it("streams events sharing one id and stops after the terminal event", async () => {
    const { socket, client } = makeClient();
    const connected = client.connect();
    socket.open();
    await connected;

    const events: string[] = [];
    client.chatSend({ text: "hello" }, (ev) => events.push(ev.type));

    socket.message({ jsonrpc: "2.0", result: { type: "text_delta", text: "Hi" }, id: 1 });
    socket.message({ jsonrpc: "2.0", result: { type: "text_delta", text: " there" }, id: 1 });
    socket.message({ jsonrpc: "2.0", result: { type: "done" }, id: 1 });
    // A message after the terminal event, still carrying the same id, must
    // not be delivered again -- the stream is closed once terminal fires.
    socket.message({ jsonrpc: "2.0", result: { type: "text_delta", text: "late" }, id: 1 });

    expect(events).toEqual(["text_delta", "text_delta", "done"]);
  });

  it("delivers exactly one terminal event: error, done, or aborted -- never more than one", async () => {
    const { socket, client } = makeClient();
    const connected = client.connect();
    socket.open();
    await connected;

    const events: string[] = [];
    client.chatSend({ text: "hello" }, (ev) => events.push(ev.type));
    socket.message({ jsonrpc: "2.0", result: { type: "tool_call_start", tool: "retrieve", id: "t1", input: {} }, id: 1 });
    socket.message({
      jsonrpc: "2.0",
      result: { type: "tool_result", tool: "retrieve", id: "t1", input: {}, output: null, error: "not found" },
      id: 1,
    });
    socket.message({ jsonrpc: "2.0", result: { type: "error" }, id: 1 });

    expect(events).toEqual(["tool_call_start", "tool_result", "error"]);
  });

  it("a JSON-RPC-level error before streaming starts surfaces as a single error event", async () => {
    const { socket, client } = makeClient();
    const connected = client.connect();
    socket.open();
    await connected;

    const events: unknown[] = [];
    client.chatSend({ text: "hello", agentId: "nope" }, (ev) => events.push(ev));
    socket.message({ jsonrpc: "2.0", error: { code: -32602, message: "Unknown agent" }, id: 1 });

    expect(events).toEqual([{ type: "error", message: "Unknown agent" }]);
  });

  it("two concurrent chat.send calls don't cross streams", async () => {
    const { socket, client } = makeClient();
    const connected = client.connect();
    socket.open();
    await connected;

    const eventsA: string[] = [];
    const eventsB: string[] = [];
    client.chatSend({ text: "A" }, (ev) => eventsA.push(ev.type));
    client.chatSend({ text: "B" }, (ev) => eventsB.push(ev.type));

    socket.message({ jsonrpc: "2.0", result: { type: "text_delta", text: "a1" }, id: 1 });
    socket.message({ jsonrpc: "2.0", result: { type: "text_delta", text: "b1" }, id: 2 });
    socket.message({ jsonrpc: "2.0", result: { type: "done" }, id: 1 });
    socket.message({ jsonrpc: "2.0", result: { type: "done" }, id: 2 });

    expect(eventsA).toEqual(["text_delta", "done"]);
    expect(eventsB).toEqual(["text_delta", "done"]);
  });
});

describe("GoclawClient connection loss", () => {
  it("rejects pending calls and synthesizes an error event for active streams on close", async () => {
    const { socket, client } = makeClient();
    const connected = client.connect();
    socket.open();
    await connected;

    const p = client.sessionList();
    const events: unknown[] = [];
    client.chatSend({ text: "hi" }, (ev) => events.push(ev));

    socket.close();

    await expect(p).rejects.toThrow("Chat connection closed.");
    expect(events).toEqual([{ type: "error", message: "Chat connection closed." }]);
  });
});
