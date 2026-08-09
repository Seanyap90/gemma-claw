# goclaw runtime WebSocket contract (P6-1, NITRO-CKO-BACKLOG.md)

Captured directly from the vendored fork (`goclaw/vendor/goclaw/internal/gateway/`),
not from memory or the SPEC's description of it. **No task in P6 may assume
this shape without re-reading this file** — see P6-1's own do-not-modify note.

Source of truth: `goclaw/vendor/goclaw/internal/gateway/websocket.go` (the
handler) and `server.go` (route registration), against this repo's live
`goclaw.json5` (single agent `"default"`, no auth token configured).

## Connect

`GET /ws` on the gateway port (`18789` in this deployment, published at
`127.0.0.1:18789` and the Tailscale IP `100.115.180.59:18789` per
`docker-compose.yml`). Upgrades to a WebSocket.

- **Origin check.** `goclaw.json5`'s `gateway.allowedOrigins` is a strict
  allowlist once any entry is configured (no localhost/127.0.0.1 fallback —
  see `goclaw/patches/0002-configurable-allowed-origins.patch`). This
  deployment lists `http://100.115.180.59:18789`, `http://localhost:18789`,
  `http://127.0.0.1:18789`. A browser client's origin must be one of these
  exactly, or the upgrade is rejected.
- **Auth.** `goclaw.json5` sets no `gateway.auth.token`, so
  `BearerAuthMiddleware` is never installed (`server.go`'s `NewServer`: the
  middleware is only added `if o.AuthToken != ""`). No `Authorization` header
  is required or checked today. If a token is ever configured, it would be a
  bearer header on the HTTP upgrade request, not a WS-level message.
- **Message size.** 1 MiB max per frame (`conn.SetReadLimit`).
- **Rate limit.** Per-connection token bucket, 30 messages/sec, burst 30.
  Exceeding it gets a JSON-RPC error (`-32000`, "rate limit exceeded") with
  `id: null` and the message is otherwise dropped (not queued).

## Envelope

JSON-RPC 2.0 over each WS text frame, both directions.

Request (client → server):
```json
{ "jsonrpc": "2.0", "method": "chat.send", "params": { ... }, "id": <any> }
```

Response (server → client) — note the same `id` echoed back, and that one
request can produce MANY responses sharing that `id` (see chat.send below,
which streams):
```json
{ "jsonrpc": "2.0", "result": { ... }, "id": <same id> }
{ "jsonrpc": "2.0", "error": { "code": -32602, "message": "..." }, "id": <same id> }
```

Transport-level parse errors (invalid JSON on the wire) get `id: null`, since
there was no request to correlate to.

Standard JSON-RPC error codes in use: `-32700` parse error, `-32601` method
not found, `-32602` invalid params, `-32603` internal (session/provider/
scheduler errors), `-32000` rate limit (non-standard, app-defined).

## Methods

### `chat.send` — the one that matters for P6-2/P6-4

Params:
```ts
{ agentId?: string; text: string; sessionKey?: string } // agentId defaults "default"
```

This deployment has exactly one agent, `"default"` (`goclaw.json5`), so
`agentId` can be omitted. Unknown `agentId` → `-32602` "Unknown agent".

Session resolution order: explicit `sessionKey` param → the connection's own
last-used session for that `agentId` (tracked server-side per
`*websocket.Conn`) → literal `"ws_default"`.

**Streams.** One `chat.send` call produces a SEQUENCE of `result` messages,
all carrying the request's `id`, terminated by exactly one of `done`,
`error`, or `aborted` (never more than one terminal event per call):

| `result.type` | Shape | Meaning |
|---|---|---|
| `text_delta` | `{ type, text }` | Streamed model output, append-only |
| `tool_call_start` | `{ type, tool, id, input }` | A tool call began |
| `tool_result` | `{ type, tool, id, input, output, error, images? }` | Tool call finished; `images` is `[{ mimeType, data: base64 }]`, present only if the tool returned any |
| `done` | `{ type }` | Terminal: run completed normally |
| `error` | `{ type, message }` | Terminal: run failed |
| `aborted` | `{ type }` | Terminal: `chat.abort` was called mid-run |

A JSON-RPC-level `error` (params invalid, unknown agent, provider missing,
session load failure) is a SEPARATE, single, immediate response — it happens
before the streaming run even starts, so it is never mixed with the
`text_delta`/`tool_*`/terminal sequence above.

**Grounding degrades to a stated outage, never to the generated summary**
(I-NC11, §7.4, P6-2's own acceptance test) — this is a property of what
`agent.Runtime.Run`'s tool calls do server-side (e.g. a `retrieve`/`digest`
tool erroring produces a `tool_result` with `error` set, or the run itself
ends in `error`), not something P6-2's client needs to fabricate. The client's
job is to render a `tool_result.error` or a terminal `error` as an outage
message, not silently drop it.

**Disconnect mid-run.** If the client goes away while a run is streaming, the
server keeps draining `agent.Runtime.Run`'s event channel (so the run isn't
blocked and the session is still persisted server-side as it goes) but stops
writing to the dead connection after the first failed write. No server-side
notion of "resume this run's stream" exists — reconnecting gets a fresh
connection with no in-flight run attached; the session's persisted history
(via `session.history`) reflects whatever completed before the disconnect.

### `chat.abort`

Params: none read (any body accepted). Cancels the current run's context for
this connection, if one is active. Always returns `{ ok: true }` — including
when there was nothing to abort.

### `session.list` / `session.new` / `session.switch` / `session.history` / `session.clear`

- `session.list` — `{ agentId? }` → `{ sessions: [{ key, entryCount, createdAt, lastActivity, active }] }`. `active` is relative to THIS connection's tracked session for that agent, not a global notion.
- `session.new` — `{ agentId?, name? }` → `{ sessionKey }`. Key is `"ws_" + name` (name defaults to a timestamp). Fails (`-32602`) if that key already exists. Sets the new session active for this connection.
- `session.switch` — `{ agentId?, sessionKey }` (required) → `{ sessionKey }`. Sets active for this connection; does not verify the session exists (`Load` creates on demand later).
- `session.history` — `{ agentId?, sessionKey? }` (sessionKey resolves the same three-step order as `chat.send`) → `{ entries: [...] }`, one of `message` (`{ type, role, text }`), `tool_call` (`{ type, tool, id, input }`), `tool_result` (`{ type, tool_call_id, output, error, images? }`). Compaction-summary entries are filtered out server-side.
- `session.clear` — `{ agentId?, sessionKey? }` → `{ ok: true }`. Deletes the resolved session file.

**Session identity is per-connection, not per-user.** `activeSessionKeys` is
keyed by `*websocket.Conn` in the handler's own memory — it does not survive
a reconnect and is not shared across tabs/connections. Every new WS
connection starts with no active session per agent until `chat.send`
(implicit `"ws_default"`), `session.new`, or `session.switch` sets one.

### `agent.status`

No params. → `{ agents: [{ id, name, model, workspace }] }` — the configured
agent list (one entry, `"default"`, in this deployment).

### `jobs.*` (list/pause/resume/remove/update)

Cron job scheduler control — out of scope for P6-2/P6-4, not chat-related.
`-32603` "Job scheduler not available" if none is wired (it is, in this
deployment). Included here only because they share the same dispatch table.

## Reconnect behavior

There is no reconnect protocol at the WS layer — no resume token, no replay
of missed events. A client that drops mid-stream must: reconnect a fresh
`GET /ws`, call `session.switch` (or rely on `"ws_default"`) to reattach to
the same session, then `session.history` to recover what was said, and
`chat.send` again for anything new. An in-flight run at disconnect time is
NOT resumed or re-streamed — its tail is lost from the client's point of
view even though the server persisted it to the session.
