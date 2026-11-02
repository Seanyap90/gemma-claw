/* Client for goclaw's runtime WebSocket (P6-2, NITRO-CKO-BACKLOG.md), built
   strictly from P6-1's captured contract (frontend/docs/chat-ws-contract.md)
   -- not from assumptions about what a chat WS "usually" looks like. Talks
   to the same-origin /agent proxy (vite.config.ts), never the port directly,
   for the same reason the CKO and local-engine clients do (see their own
   comments): "localhost" resolves against the browser's host, not the
   stack's, and goclaw's own origin allowlist doesn't include the dev
   server's origin anyway.

   Scope note: this is P6-2's chat ROUTE only. Chat turns are still persisted
   client-side (repo.putChat, IndexedDB) rather than through the not-yet-
   built P3-3 HTTP store -- see NITRO-CKO-BACKLOG.md's P6 circular-dependency
   finding for why that's deliberate, not an oversight. */

// The proxy (vite.config.ts's GOCLAW_PREFIX) only strips "/agent" and
// forwards whatever follows -- goclaw's actual WS route is "/ws" (P6-1's
// contract doc), so the client must ask for the full path, not the prefix.
const DEFAULT_URL = "/agent/ws";

export interface ChatSendParams {
  text: string;
  agentId?: string;
  sessionKey?: string;
  /** DD-2-4 (ADR-DD9): structured grounding for goclaw's decide stage.
   *  Optional and additive -- an older goclaw ignores the unknown field. */
  grounding?: ChatGrounding;
}

/** DD-2-4: what the turn was grounded on. `conversationKey` is the stable,
 *  un-suffixed session key (goclaw's own session keys are per turn). */
export interface ChatGrounding {
  conversationKey: string;
  scope: "note" | "corpus" | "scope";
  question: string;
  passages: { source_id: string; chunk_index: number; text: string }[];
  /** Earlier turns, when they aren't a prefix of the message text (whole-source turns). */
  history?: { role: "user" | "assistant"; text: string }[];
}

/** DD-2-5: one decide-stage answer (media-worker decide.Decision). Ids and
 *  option keys are opaque here; the consumer decides what they mean. */
export interface Decision {
  id: string;
  kind: "choice" | "noul" | "score";
  answer: string | boolean | number | null;
  probabilities: Record<string, number> | null;
  confidence: number | null;
  calibrated: boolean;
  abstained: boolean;
  reason: string | null;
  backend: string;
  model_id: string;
  latency_ms: number;
}

export interface ToolImage {
  mimeType: string;
  data: string; // base64
}

export type ChatEvent =
  | { type: "text_delta"; text: string }
  | { type: "tool_call_start"; tool: string; id: string; input: unknown }
  | {
      type: "tool_result";
      tool: string;
      id: string;
      input: unknown;
      output: unknown;
      error?: string;
      images?: ToolImage[];
    }
  // P7-2 (NITRO-CKO-BACKLOG.md; ADR-11): the model proposed invoking a
  // registered capability. This is NOT a terminal event -- the run still
  // ends in `done` right after, same as an ordinary tool_result -- and
  // nothing executes until a separate chatConfirm() call.
  | { type: "capability_proposal"; proposalId: string; name: string; arguments: unknown }
  // F-1 (CR-SPEC §11, ADR-CR8): a structured request for a capability that
  // does not exist yet. Nothing executes; the frontend renders a marker.
  | { type: "capability_gap"; gapId: string; description: string }
  // DD-2-5: decide-stage results. Not terminal: one may arrive before the
  // first token (sync questions) and one just before `done` (async).
  | { type: "decision"; decisions: Decision[] }
  | { type: "done" }
  | { type: "error"; message: string }
  | { type: "aborted" };

export interface ChatConfirmResult {
  ok: boolean;
  executed: boolean;
  status?: number;
  result?: unknown;
  error?: string;
}

export interface SessionInfo {
  key: string;
  entryCount: number;
  createdAt: number;
  lastActivity: number;
  active: boolean;
}

export type HistoryEntry =
  | { type: "message"; role: string; text: string }
  | { type: "tool_call"; tool: string; id: string; input: unknown }
  | { type: "tool_result"; tool_call_id: string; output: unknown; error?: string; images?: ToolImage[] };

interface JsonRpcResponse {
  jsonrpc: "2.0";
  result?: unknown;
  error?: { code: number; message: string };
  id: number | string | null;
}

/* WebSocket is narrowed to just what this module uses, so a test can inject
   a fake without implementing the full browser interface. */
export interface MinimalSocket {
  send(data: string): void;
  close(): void;
  addEventListener(type: "open" | "message" | "close" | "error", cb: (ev?: { data: string }) => void): void;
}

export type SocketFactory = (url: string) => MinimalSocket;

const defaultSocketFactory: SocketFactory = (url) => {
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  const abs = url.startsWith("ws") ? url : `${proto}//${window.location.host}${url}`;
  return new WebSocket(abs);
};

/** One connection, JSON-RPC request/response correlation by id.
 *  `chat.send` is the one method whose response is a STREAM (many `result`
 *  messages sharing one id, terminated by exactly one of
 *  done/error/aborted) -- everything else is a single response, handled by
 *  `call`. */
export class GoclawClient {
  private socket: MinimalSocket | null = null;
  private nextId = 1;
  private pending = new Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void }>();
  private streams = new Map<number, (ev: ChatEvent) => void>();

  constructor(
    private readonly url: string = DEFAULT_URL,
    private readonly makeSocket: SocketFactory = defaultSocketFactory,
  ) {}

  connect(): Promise<void> {
    return new Promise((resolve, reject) => {
      const socket = this.makeSocket(this.url);
      this.socket = socket;
      socket.addEventListener("open", () => resolve());
      socket.addEventListener("error", () => reject(new Error("Couldn't connect to the chat runtime.")));
      socket.addEventListener("close", () => {
        // Any call still waiting when the connection drops gets a rejection
        // rather than hanging forever; a streaming chat.send gets a
        // synthetic "error" event so its caller's terminal-event handling
        // (which decides what the user sees) runs exactly once either way.
        for (const { reject } of this.pending.values()) reject(new Error("Chat connection closed."));
        this.pending.clear();
        for (const onEvent of this.streams.values()) {
          onEvent({ type: "error", message: "Chat connection closed." });
        }
        this.streams.clear();
      });
      socket.addEventListener("message", (ev) => this.onMessage(ev!.data));
    });
  }

  close(): void {
    this.socket?.close();
  }

  private onMessage(raw: string): void {
    let msg: JsonRpcResponse;
    try {
      msg = JSON.parse(raw);
    } catch {
      return; // not JSON-RPC we can correlate; ignore rather than throw
    }
    if (typeof msg.id !== "number") return; // rate-limit errors etc. carry id: null

    const stream = this.streams.get(msg.id);
    if (stream) {
      if (msg.error) {
        stream({ type: "error", message: msg.error.message });
        this.streams.delete(msg.id);
        return;
      }
      const event = msg.result as ChatEvent;
      stream(event);
      if (event.type === "done" || event.type === "error" || event.type === "aborted") {
        this.streams.delete(msg.id);
      }
      return;
    }

    const p = this.pending.get(msg.id);
    if (!p) return;
    this.pending.delete(msg.id);
    if (msg.error) p.reject(new Error(msg.error.message));
    else p.resolve(msg.result);
  }

  private send(method: string, params: unknown, id: number): void {
    if (!this.socket) throw new Error("Not connected.");
    this.socket.send(JSON.stringify({ jsonrpc: "2.0", method, params, id }));
  }

  private call<T>(method: string, params: unknown = {}): Promise<T> {
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject });
      this.send(method, params, id);
    });
  }

  /** Streams `onEvent` until a terminal event (done/error/aborted); returns
   *  the request id so the caller can correlate a later `chatAbort` (goclaw
   *  cancels whatever run is active on this connection, not by id, but the
   *  id is still useful for the caller's own bookkeeping). */
  chatSend(params: ChatSendParams, onEvent: (ev: ChatEvent) => void): number {
    const id = this.nextId++;
    this.streams.set(id, onEvent);
    this.send("chat.send", params, id);
    return id;
  }

  chatAbort(): Promise<{ ok: boolean }> {
    return this.call("chat.abort", {});
  }

  /** Resolves a capability_proposal event: confirm=true actually runs it
   *  (the ONLY path that ever does, per handleChatConfirm's own doc
   *  comment -- goclaw/vendor/goclaw/internal/gateway/websocket.go);
   *  confirm=false records the decline. Either way the proposal is
   *  single-use server-side, so calling this twice for the same
   *  proposalId rejects the second call.
   *
   *  sourceIds (Task 3, CR-diagnose-error-session-2026-09-08.md §4.5
   *  follow-on): the caller's already-resolved scope for a folder/scope
   *  chat confirmation. Optional -- omit for note chat (one implicit
   *  source) and corpus chat (deliberately unscoped). When present,
   *  handleChatConfirm scopes passage_set retrieval to this set instead of
   *  whatever source_id the model's proposal arguments carried, which is
   *  what keeps a folder-scoped capability run from leaking outside the
   *  folder (the model is never trusted to enumerate or preserve a scope
   *  it was handed -- R1's thesis, applied here). */
  chatConfirm(proposalId: string, confirm: boolean, sourceIds?: string[]): Promise<ChatConfirmResult> {
    return this.call("chat.confirm", { proposalId, confirm, sourceIds });
  }

  sessionList(agentId?: string): Promise<{ sessions: SessionInfo[] }> {
    return this.call("session.list", { agentId });
  }

  sessionNew(agentId?: string, name?: string): Promise<{ sessionKey: string }> {
    return this.call("session.new", { agentId, name });
  }

  sessionSwitch(sessionKey: string, agentId?: string): Promise<{ sessionKey: string }> {
    return this.call("session.switch", { agentId, sessionKey });
  }

  sessionHistory(agentId?: string, sessionKey?: string): Promise<{ entries: HistoryEntry[] }> {
    return this.call("session.history", { agentId, sessionKey });
  }

  sessionClear(agentId?: string, sessionKey?: string): Promise<{ ok: boolean }> {
    return this.call("session.clear", { agentId, sessionKey });
  }
}
