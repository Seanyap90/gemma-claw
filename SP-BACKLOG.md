# SP — Session Persistence Backlog

**Authority:** This backlog. No upstream SPEC — the fixes are derived from traced code paths in the
pinned goclaw source (`c24c50b`) plus gemma-openclaw's patches `0001–0006`.
**Audience:** an implementing model that **must never make architectural decisions**.
**Date:** 2026-07-29

---

## How to use this backlog

Execute **one task at a time, in dependency order**. For each task:

1. Read the task fully before starting.
2. Change only the files listed under **Files Touched**.
3. Run the **Acceptance Test** and report its actual output.
4. **Stop and report** if the task cannot be completed exactly as written.

**If implementation requires a decision not specified here — stop and report. Do not guess, do not
pick a reasonable default, do not "improve" the design while implementing.**

---

## Context

Two bugs traced in the pinned goclaw source:

1. **Run kill on disconnect.** When a WebSocket connection closes (tab close, navigate away), the
   disconnect `defer` in `internal/gateway/websocket.go` `Handle()` calls `cancel()` on the
   connection's active run context. This sends SIGKILL to any in-flight bash tool
   (`exec.CommandContext`), killing `transcribe_and_store.sh` mid-ingest. The runtime then checks
   `ctx.Err()` and returns `EventAborted` *before* `Session.Append(ToolResultEntry…)`, so the
   session JSONL never records the result.

2. **Session selection not persisted.** `activeSessionKeys` is keyed by `*websocket.Conn` and lives
   only in server memory. A new page load or auto-reconnect opens a new conn, so every session RPC
   falls back to `ws_default`. The frontend stores theme/tool-visibility in `localStorage` but
   never persists the selected session.

A third concern (atomic chunk writes) was investigated and found **already solved** by
`_write_memory_entries.sh`'s staging-dir + atomic-rename pattern (CKO A4). No work needed.

---

## SP-A: Detach run lifetime from WebSocket connection

**Goal:** An in-flight agent run survives the WebSocket closing. Only an explicit `chat.abort`
cancels a run.

### SP-A1 — Create patch `0007-detach-run-from-conn.patch`

**What to change:** In `internal/gateway/websocket.go`, function `Handle()`, the disconnect
`defer` block (approximately lines 130–137 in the pinned source):

```go
defer func() {
    // Cancel any active run for this connection to prevent orphaned goroutines
    h.mu.Lock()
    if cancel, ok := h.activeRuns[conn]; ok {
        cancel()
        delete(h.activeRuns, conn)
    }
    delete(h.activeSessionKeys, conn)
    h.mu.Unlock()
}()
```

**Replace with** (remove the `cancel()` call and the `delete(h.activeRuns, conn)` — the
streaming goroutine's own `defer` already handles both when the run finishes naturally):

```go
defer func() {
    h.mu.Lock()
    delete(h.activeSessionKeys, conn)
    h.mu.Unlock()
}()
```

**Why this is safe:**
- The run goroutine's own `defer` (in `handleChatSend`, the `go func()` block) already calls
  `runCancel()` and `delete(h.activeRuns, conn)` when the run completes.
- `writeJSON` on a closed conn logs an error and returns — no panic, no block.
- Runs are bounded by `maxTurns: 6` + bash `defaultBashTimeout`, so they always terminate.
- `chat.abort` still works: it calls `cancel()` via `activeRuns[conn]` before the conn closes.

**Files Touched:**
- `goclaw/patches/0007-detach-run-from-conn.patch` (new file)

**Patch format:** Follow the exact style of `0001-memory-autoreload.patch` — a `git diff` against
the pinned commit. The diff targets `internal/gateway/websocket.go`.

The patch context lines must match the pinned source at commit `c24c50ba2d16daff6aa2809b6c1a6f592977ae54`.
No other patches modify this function, so the context is the original source verbatim.

**Acceptance Test:**
```bash
# 1. Patch applies cleanly against the pinned source
cd /tmp && rm -rf sp-test && git clone --quiet https://github.com/sausheong/goclaw.git sp-test \
  && cd sp-test && git checkout --quiet c24c50ba2d16daff6aa2809b6c1a6f592977ae54 \
  && git apply --check /home/seanai/gemma-openclaw/goclaw/patches/0007-detach-run-from-conn.patch \
  && echo "PASS: patch applies" || echo "FAIL: patch does not apply"

# 2. All prior patches still apply (no conflict)
for p in /home/seanai/gemma-openclaw/goclaw/patches/000[1-6]-*.patch; do
  git apply --check "$p" || echo "FAIL: $p conflicts"
done
echo "PASS: no conflicts with 0001-0006"

# 3. Verify the patched file no longer contains cancel() in the disconnect defer
git apply /home/seanai/gemma-openclaw/goclaw/patches/0007-detach-run-from-conn.patch
grep -A5 'delete(h.activeSessionKeys' internal/gateway/websocket.go | grep -q 'cancel()' \
  && echo "FAIL: cancel() still present" || echo "PASS: cancel() removed from disconnect defer"
```

Expected: all three PASS.

### SP-A2 — Register both patches in Dockerfile

**Note:** This task registers both 0007 AND 0008. Do not execute until both SP-A1 and SP-B1 are
complete. (SP-B2 is merged into this task to avoid two edits to the same line.)

**What to change:** In `goclaw/Dockerfile`, line 22 currently reads:

```dockerfile
    && git -C goclaw apply --verbose /patches/0006-raise-tool-result-limit.patch
```

(No trailing `\` — it is the end of the `RUN` chain.)

Replace that line with these three lines:

```dockerfile
    && git -C goclaw apply --verbose /patches/0006-raise-tool-result-limit.patch \
    && git -C goclaw apply --verbose /patches/0007-detach-run-from-conn.patch \
    && git -C goclaw apply --verbose /patches/0008-persist-session-selection.patch
```

The last line has NO trailing `\` (it is the new end of the chain). The indentation is four spaces
plus `&&`, matching every other line in the block.

**Files Touched:**
- `goclaw/Dockerfile`

**Acceptance Test:**
```bash
grep -q '0007-detach-run-from-conn.patch' /home/seanai/gemma-openclaw/goclaw/Dockerfile \
  && grep -q '0008-persist-session-selection.patch' /home/seanai/gemma-openclaw/goclaw/Dockerfile \
  && echo "PASS" || echo "FAIL"
# Verify trailing backslash on 0006 line and no trailing backslash on 0008 line
grep '0006.*patch' /home/seanai/gemma-openclaw/goclaw/Dockerfile | grep -q '\\$' \
  && echo "PASS: 0006 line has continuation" || echo "FAIL: 0006 line missing backslash"
grep '0008.*patch' /home/seanai/gemma-openclaw/goclaw/Dockerfile | grep -qv '\\$' \
  && echo "PASS: 0008 line has no continuation" || echo "FAIL: 0008 line has spurious backslash"
```

---

## SP-B: Persist selected session in localStorage

**Goal:** When the user selects a session or creates a new one, it survives page reload and
reconnect. On page load, the frontend restores the last-used session instead of defaulting to
`ws_default`.

### SP-B1 — Create patch `0008-persist-session-selection.patch`

**What to change:** In `internal/gateway/chat.go`, the embedded JavaScript. Three insertion points:

**B1a — Save on session change.** In the `sessionSelect.addEventListener('change', …)` handler,
add as the first line inside the function body:

```javascript
localStorage.setItem('goclaw-active-session', sessionSelect.value);
```

**B1b — Save on new session.** In the `session.new` response handler (the block
`if (resp.id === 'session-new')`), after the `loadSessions()` call and before `return`, add:

```javascript
if (resp.result && resp.result.sessionKey) {
    localStorage.setItem('goclaw-active-session', resp.result.sessionKey);
}
```

Note: the existing code already has `if (resp.result && resp.result.sessionKey)` wrapping
`loadSessions()`. The localStorage write goes inside that same `if` block, after `loadSessions()`.

**B1c — Restore on session list load.** In the `session.list` response handler (the block
`if (resp.id === 'sessions')`), after the `for` loop that populates `sessionSelect` and before
the "Load history for the active session" comment, add:

```javascript
var savedSession = localStorage.getItem('goclaw-active-session');
if (savedSession) {
    for (var j = 0; j < sessionSelect.options.length; j++) {
        if (sessionSelect.options[j].value === savedSession) {
            sessionSelect.selectedIndex = j;
            break;
        }
    }
}
```

This replaces the server's `active` flag preference with the client's saved preference, but only
if the saved session still exists in the list. If it doesn't (deleted), the server's default
stands — no error, no stale reference.

**B1d — Also send session.switch to the server** so the server-side `activeSessionKeys` map stays
in sync. After the B1c block and before the existing `session.history` send, add:

```javascript
ws.send(JSON.stringify({
    jsonrpc: '2.0',
    method: 'session.switch',
    params: { agentId: agentSelect.value, sessionKey: sessionSelect.value },
    id: 'session-restore'
}));
```

**Files Touched:**
- `goclaw/patches/0008-persist-session-selection.patch` (new file)

**Patch context:** This file IS modified by `0005-frontend-frame-img.patch`. The patch must be
written against the state of `chat.go` AFTER `0005` has been applied. To get the correct context:

```bash
cd /tmp && rm -rf sp-ctx && git clone --quiet https://github.com/sausheong/goclaw.git sp-ctx \
  && cd sp-ctx && git checkout --quiet c24c50ba2d16daff6aa2809b6c1a6f592977ae54 \
  && for p in /home/seanai/gemma-openclaw/goclaw/patches/000[1-6]-*.patch; do git apply "$p"; done
# Now internal/gateway/chat.go is in the correct state for diffing.
```

Generate the patch by editing `chat.go` in this tree, then `git diff internal/gateway/chat.go`.

**Acceptance Test:**
```bash
# 1. Patch applies cleanly after 0001-0006 (0007 touches a different file and is not needed)
cd /tmp && rm -rf sp-test2 && git clone --quiet https://github.com/sausheong/goclaw.git sp-test2 \
  && cd sp-test2 && git checkout --quiet c24c50ba2d16daff6aa2809b6c1a6f592977ae54 \
  && for p in /home/seanai/gemma-openclaw/goclaw/patches/000[1-6]-*.patch; do git apply "$p"; done \
  && git apply --check /home/seanai/gemma-openclaw/goclaw/patches/0008-persist-session-selection.patch \
  && echo "PASS: patch applies after 0001-0006" || echo "FAIL"

# 2. localStorage calls present
git apply /home/seanai/gemma-openclaw/goclaw/patches/0008-persist-session-selection.patch
COUNT=$(grep -c 'goclaw-active-session' internal/gateway/chat.go)
test "$COUNT" -ge 4 && echo "PASS: $COUNT localStorage refs (>= 4)" \
  || echo "FAIL: only $COUNT localStorage refs"

# 3. session.switch sent on restore
grep -q 'session-restore' internal/gateway/chat.go \
  && echo "PASS: session.switch sent on restore" || echo "FAIL"
```

---

## SP-C: Build verification

### SP-C0 — From-scratch build of all three images

**Goal:** Verify that `docker compose build` succeeds from scratch (no layer cache) for all three
services. This catches: patch apply failures in the goclaw Dockerfile, Go compile errors from our
edits, and any base-image or dependency-fetch issues in llama-server and media-worker.

**What to do:**

```bash
cd /home/seanai/gemma-openclaw
docker compose build --no-cache goclaw 2>&1 | tail -30
echo "goclaw exit: $?"
```

Only `goclaw` needs `--no-cache` (it's the only image with new patches). The other two images
(`llama-server`, `media-worker`) are unchanged and can use layer cache:

```bash
docker compose build llama-server 2>&1 | tail -5
echo "llama-server exit: $?"
docker compose build media-worker 2>&1 | tail -5
echo "media-worker exit: $?"
```

**Files Touched:** none (build-only).

**Acceptance Test:** All three `exit: 0`. The goclaw build log shows all eight patches applied
(`0001` through `0008`) with no errors, and `go build` succeeds. Report the full list of
"Applied patch … cleanly" lines from the build log.

**If the goclaw build fails:**
- If a patch fails to apply: report the exact error. The patch file is wrong and must be
  regenerated — do not modify the Dockerfile or the goclaw source, only the `.patch` file.
- If Go compilation fails: report the exact compiler error. The patch introduced a syntax or
  type error — do not modify the Dockerfile, only the `.patch` file.

### SP-C1 — Start stack and health check

**Depends on:** SP-C0 (all images built).

**What to do:**

```bash
cd /home/seanai/gemma-openclaw
docker compose up -d
sleep 10
docker compose ps
curl -fsS http://localhost:18789/health && echo "PASS: goclaw health" || echo "FAIL: goclaw health"
curl -fsS http://localhost:8080/health && echo "PASS: llama health" || echo "FAIL: llama health"
```

**Files Touched:** none.

**Acceptance Test:** Both health checks return OK. `docker compose ps` shows all three services
running (llama-server may still be loading the model — its healthcheck has `start_period: 180s`,
so "starting" is acceptable). Report the `docker compose ps` output.

### SP-C2 — Manual session persistence test

**Depends on:** SP-C1.

**What to do:** Open `http://localhost:18789/chat` in a browser. Perform these steps in order:

1. Create a new session (click "New", name it `test-persist`).
2. Send a short message ("hello").
3. Verify the response appears.
4. Reload the page (F5).
5. Verify the session dropdown shows `ws_test-persist` selected (not `ws_default`).
6. Verify the chat history from step 2 is visible.

**Acceptance Test:** Steps 5 and 6 pass. Report the actual session shown in the dropdown after
reload.

### SP-C3 — Manual ingest-survives-navigation test

**Depends on:** SP-C1 (and llama-server fully healthy — wait for its healthcheck to pass).

**What to do:** Open `http://localhost:18789/chat` in a browser:

1. Paste a short YouTube URL to trigger ingestion.
2. As soon as the tool call starts (you see the `transcribe_and_store.sh` call), close the tab.
3. Wait 60 seconds (ingest typically completes in 30-90s).
4. Reopen `http://localhost:18789/chat`.
5. Check session history — the ingest tool result should be present.
6. Ask a question about the video — retrieval should return chunks.

**Acceptance Test:** Steps 5 and 6 pass. Report whether the tool result appeared in history and
whether retrieval returned chunks. If no short video is available, skip this test and report
"skipped — no test video".

---

## Dependency graph

```
SP-A1 ──┐
        ├─→ SP-A2 → SP-C0 → SP-C1 ─→ SP-C2
SP-B1 ──┘                           ─→ SP-C3
```

SP-A1 and SP-B1 are independent of each other and may be executed in parallel.
SP-A2 depends on both (it registers both patches in the Dockerfile).
SP-C0 through SP-C3 are sequential.
