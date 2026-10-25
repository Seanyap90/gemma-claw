package gateway

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"sync"
	"time"

	"github.com/gorilla/websocket"
	"github.com/sausheong/cortex"
	"github.com/sausheong/goclaw/internal/agent"
	"github.com/sausheong/goclaw/internal/config"
	"github.com/sausheong/goclaw/internal/decide"
	"github.com/sausheong/goclaw/internal/llm"
	"github.com/sausheong/goclaw/internal/memory"
	"github.com/sausheong/goclaw/internal/session"
	"github.com/sausheong/goclaw/internal/skill"
	"github.com/sausheong/goclaw/internal/tools"
)

// JSONRPCRequest is a JSON-RPC 2.0 request.
type JSONRPCRequest struct {
	JSONRPC string          `json:"jsonrpc"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params"`
	ID      any             `json:"id"`
}

// JSONRPCResponse is a JSON-RPC 2.0 response.
type JSONRPCResponse struct {
	JSONRPC string `json:"jsonrpc"`
	Result  any    `json:"result,omitempty"`
	Error   any    `json:"error,omitempty"`
	ID      any    `json:"id"`
}

// pendingProposal (P7-2, NITRO-CKO-BACKLOG.md; ADR-11) is a capability
// proposal awaiting an explicit chat.confirm before media-worker's run route
// is ever called. Single-use: handleChatConfirm deletes it on first use, so
// a proposal cannot be replayed/double-executed.
type pendingProposal struct {
	AgentID    string
	SessionKey string
	ToolCallID string
	Name       string
	Arguments  json.RawMessage
}

// WebSocketHandler handles WebSocket connections and JSON-RPC dispatch.
type WebSocketHandler struct {
	providers          map[string]llm.LLMProvider
	tools              *tools.Registry
	sessionStore       *session.Store
	config             *config.Config
	jobScheduler       tools.JobScheduler
	skills             *skill.Loader
	memory             *memory.Manager
	cortex             *cortex.Cortex
	activeRuns         map[*websocket.Conn]context.CancelFunc
	activeSessionKeys  map[*websocket.Conn]map[string]string // conn → agentID → sessionKey
	activeProposals    map[*websocket.Conn]map[string]pendingProposal // conn → proposalId → proposal
	capabilitiesURL    string // media-worker base URL, e.g. http://media-worker:9000
	capabilitiesAPIKey string
	httpClient         *http.Client
	upgrader           websocket.Upgrader
	mu                 sync.RWMutex
}

// NewWebSocketHandler creates a new WebSocket handler.
func NewWebSocketHandler(
	providers map[string]llm.LLMProvider,
	toolReg *tools.Registry,
	sessionStore *session.Store,
	cfg *config.Config,
) *WebSocketHandler {
	return &WebSocketHandler{
		providers:         providers,
		tools:             toolReg,
		sessionStore:      sessionStore,
		config:            cfg,
		activeRuns:        make(map[*websocket.Conn]context.CancelFunc),
		activeSessionKeys: make(map[*websocket.Conn]map[string]string),
		activeProposals:   make(map[*websocket.Conn]map[string]pendingProposal),
		httpClient:        &http.Client{Timeout: 30 * time.Second},
		upgrader: websocket.Upgrader{
			CheckOrigin: AllowedOrigins(nil), // default: localhost-only; overridden by SetOriginChecker
		},
	}
}

// SetCapabilities sets the media-worker coordinates used to execute a
// confirmed capability proposal (P7-2). Same env-sourced values the shell
// tools already use (MEDIA_URL / MEDIA_WORKER_API_KEY).
func (h *WebSocketHandler) SetCapabilities(baseURL, apiKey string) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.capabilitiesURL = baseURL
	h.capabilitiesAPIKey = apiKey
}

// SetOriginChecker sets the WebSocket origin validation function.
func (h *WebSocketHandler) SetOriginChecker(check func(*http.Request) bool) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.upgrader.CheckOrigin = check
}

// UpdateConfig hot-reloads the config.
func (h *WebSocketHandler) UpdateConfig(cfg *config.Config) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.config = cfg
}

// SetJobScheduler sets the job scheduler for jobs.* RPC methods.
func (h *WebSocketHandler) SetJobScheduler(js tools.JobScheduler) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.jobScheduler = js
}

// SetCortex sets the Cortex knowledge graph instance.
func (h *WebSocketHandler) SetCortex(cx *cortex.Cortex) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.cortex = cx
}

// SetSkills sets the skill loader for the WebSocket handler.
func (h *WebSocketHandler) SetSkills(s *skill.Loader) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.skills = s
}

// SetMemory sets the memory manager for the WebSocket handler.
func (h *WebSocketHandler) SetMemory(m *memory.Manager) {
	h.mu.Lock()
	defer h.mu.Unlock()
	h.memory = m
}

// Handle upgrades an HTTP connection to WebSocket and processes messages.
func (h *WebSocketHandler) Handle(w http.ResponseWriter, r *http.Request) {
	conn, err := h.upgrader.Upgrade(w, r, nil)
	if err != nil {
		slog.Error("websocket upgrade failed", "error", err)
		return
	}
	defer conn.Close()

	conn.SetReadLimit(1 * 1024 * 1024) // 1MB max message size

	slog.Info("websocket client connected", "remote", r.RemoteAddr)
	defer func() {
		h.mu.Lock()
		delete(h.activeSessionKeys, conn)
		delete(h.activeProposals, conn)
		h.mu.Unlock()
	}()

	// Per-connection rate limiter: max 30 messages per second.
	// Uses a token bucket that refills at 30 tokens/sec with burst of 30.
	const rateLimit = 30
	tokens := rateLimit
	lastRefill := time.Now()

	for {
		_, msg, err := conn.ReadMessage()
		if err != nil {
			if websocket.IsUnexpectedCloseError(err, websocket.CloseGoingAway, websocket.CloseNormalClosure) {
				slog.Error("websocket read error", "error", err)
			}
			return
		}

		// Refill tokens based on elapsed time
		now := time.Now()
		elapsed := now.Sub(lastRefill)
		tokens += int(elapsed.Seconds() * rateLimit)
		if tokens > rateLimit {
			tokens = rateLimit
		}
		lastRefill = now

		if tokens <= 0 {
			writeJSON(conn, JSONRPCResponse{
				JSONRPC: "2.0",
				Error:   map[string]any{"code": -32000, "message": "rate limit exceeded"},
				ID:      nil,
			})
			continue
		}
		tokens--

		var req JSONRPCRequest
		if err := json.Unmarshal(msg, &req); err != nil {
			writeJSON(conn, JSONRPCResponse{
				JSONRPC: "2.0",
				Error:   map[string]any{"code": -32700, "message": "Parse error"},
				ID:      nil,
			})
			continue
		}

		h.dispatch(conn, req)
	}
}

func (h *WebSocketHandler) dispatch(conn *websocket.Conn, req JSONRPCRequest) {
	switch req.Method {
	case "chat.send":
		h.handleChatSend(conn, req)
	case "chat.abort":
		h.handleChatAbort(conn, req)
	case "chat.confirm":
		h.handleChatConfirm(conn, req)
	case "agent.status":
		h.handleAgentStatus(conn, req)
	case "session.list":
		h.handleSessionList(conn, req)
	case "session.new":
		h.handleSessionNew(conn, req)
	case "session.switch":
		h.handleSessionSwitch(conn, req)
	case "session.history":
		h.handleSessionHistory(conn, req)
	case "session.clear":
		h.handleSessionClear(conn, req)
	case "jobs.list":
		h.handleJobsList(conn, req)
	case "jobs.pause":
		h.handleJobsPause(conn, req)
	case "jobs.resume":
		h.handleJobsResume(conn, req)
	case "jobs.remove":
		h.handleJobsRemove(conn, req)
	case "jobs.update":
		h.handleJobsUpdate(conn, req)
	default:
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32601, "message": "Method not found"},
			ID:      req.ID,
		})
	}
}

type chatSendParams struct {
	AgentID    string `json:"agentId"`
	Text       string `json:"text"`
	SessionKey string `json:"sessionKey,omitempty"`
	// Grounding (DD-2-4, ADR-DD9): optional structured grounding for the
	// agent's decide stage. Ignored unless the agent has decide.enabled.
	Grounding *decide.Grounding `json:"grounding,omitempty"`
}

func (h *WebSocketHandler) handleChatSend(conn *websocket.Conn, req JSONRPCRequest) {
	var params chatSendParams
	if err := json.Unmarshal(req.Params, &params); err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Invalid params"},
			ID:      req.ID,
		})
		return
	}

	if params.AgentID == "" {
		params.AgentID = "default"
	}

	h.mu.RLock()
	agentCfg, ok := h.config.GetAgent(params.AgentID)
	h.mu.RUnlock()

	if !ok {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Unknown agent"},
			ID:      req.ID,
		})
		return
	}

	// Resolve LLM provider
	providerName, modelName := llm.ParseProviderModel(agentCfg.Model)
	provider, ok := h.providers[providerName]
	if !ok {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "LLM provider not configured: " + providerName},
			ID:      req.ID,
		})
		return
	}

	// Load or create session — use explicit param, per-connection tracking, or default
	sessionKey := params.SessionKey
	if sessionKey == "" {
		h.mu.RLock()
		if m, ok := h.activeSessionKeys[conn]; ok {
			sessionKey = m[params.AgentID]
		}
		h.mu.RUnlock()
	}
	if sessionKey == "" {
		sessionKey = "ws_default"
	}
	sess, err := h.sessionStore.Load(params.AgentID, sessionKey)
	if err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Session error: " + err.Error()},
			ID:      req.ID,
		})
		return
	}

	// Apply agent tool policy
	var executor tools.Executor = h.tools
	if len(agentCfg.Tools.Allow) > 0 || len(agentCfg.Tools.Deny) > 0 {
		executor = tools.NewFilteredRegistry(h.tools, tools.Policy{
			Allow: agentCfg.Tools.Allow,
			Deny:  agentCfg.Tools.Deny,
		})
	}

	// Run agent
	h.mu.RLock()
	cx := h.cortex
	sk := h.skills
	mem := h.memory
	mediaURL, mediaKey := h.capabilitiesURL, h.capabilitiesAPIKey
	h.mu.RUnlock()

	rt := &agent.Runtime{
		LLM:          provider,
		Tools:        executor,
		Session:      sess,
		AgentID:      agentCfg.ID,
		AgentName:    agentCfg.Name,
		Model:        modelName,
		Workspace:    agentCfg.Workspace,
		MaxTurns:     agentCfg.MaxTurns,
		SystemPrompt: agentCfg.SystemPrompt,
		Skills:       sk,
		Memory:       mem,
		Cortex:       cx,
		// DD-2-4: nil unless the agent enables decide AND media-worker is
		// configured; the runtime then also needs the client's grounding.
		Decide:    decide.NewStage(agentCfg.Decide, mediaURL, mediaKey),
		Grounding: params.Grounding,
	}

	runCtx, runCancel := context.WithCancel(context.Background())

	// Track this run so chat.abort and disconnect can cancel it
	h.mu.Lock()
	h.activeRuns[conn] = runCancel
	h.mu.Unlock()

	events, err := rt.Run(runCtx, params.Text, nil)
	if err != nil {
		runCancel()
		h.mu.Lock()
		delete(h.activeRuns, conn)
		h.mu.Unlock()
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": err.Error()},
			ID:      req.ID,
		})
		return
	}

	// Stream events in a goroutine so the WebSocket read loop stays free
	// to process chat.abort messages.
	go func() {
		defer func() {
			runCancel()
			h.mu.Lock()
			delete(h.activeRuns, conn)
			h.mu.Unlock()
		}()

		// Once a write to conn fails (e.g. the client navigated away mid-run),
		// the connection is gone for good — gorilla/websocket does not recover
		// from a failed write. Stop attempting further writes and stop logging
		// once per event; still drain `events` so the producer (agent.Runtime.Run,
		// which persists to the session as it goes) is never blocked on a full
		// channel.
		connLost := false
		for event := range events {
			var result any
			switch event.Type {
			case agent.EventTextDelta:
				result = map[string]any{"type": "text_delta", "text": event.Text}
			case agent.EventToolCallStart:
				result = map[string]any{"type": "tool_call_start", "tool": event.ToolCall.Name, "id": event.ToolCall.ID, "input": event.ToolCall.Input}
			case agent.EventToolResult:
				r := map[string]any{"type": "tool_result", "tool": event.ToolCall.Name, "id": event.ToolCall.ID, "input": event.ToolCall.Input, "output": event.Result.Output, "error": event.Result.Error}
				if len(event.Result.Images) > 0 {
					var imgs []map[string]string
					for _, img := range event.Result.Images {
						imgs = append(imgs, map[string]string{
							"mimeType": img.MimeType,
							"data":     base64.StdEncoding.EncodeToString(img.Data),
						})
					}
					r["images"] = imgs
				}
				result = r
			case agent.EventCapabilityProposal:
				// P7-2/ADR-11: stash the proposal server-side (single-use,
				// deleted by handleChatConfirm on first use) — the client
				// gets only name/arguments/proposalId, never a way to
				// execute directly; execution only ever happens inside
				// handleChatConfirm's own HTTP call, never here.
				proposalID, _ := event.Result.Metadata["proposal_id"].(string)
				capName, _ := event.Result.Metadata["capability_name"].(string)
				capArgs, _ := event.Result.Metadata["arguments"].(json.RawMessage)
				if proposalID != "" && capName != "" {
					h.mu.Lock()
					if h.activeProposals[conn] == nil {
						h.activeProposals[conn] = make(map[string]pendingProposal)
					}
					h.activeProposals[conn][proposalID] = pendingProposal{
						AgentID:    params.AgentID,
						SessionKey: sessionKey,
						ToolCallID: event.ToolCall.ID,
						Name:       capName,
						Arguments:  capArgs,
					}
					h.mu.Unlock()
				}
				result = map[string]any{
					"type": "capability_proposal", "proposalId": proposalID,
					"name": capName, "arguments": capArgs,
				}
			case agent.EventCapabilityGap:
				// F-1 (CR-SPEC §11, ADR-CR8): the model detected a
				// capability-shaped request with no matching capability.
				// Nothing executes — the client gets the gap_id and
				// description so it can render a "not a saved capability"
				// marker. No server-side stash (unlike proposals, there
				// is nothing to confirm or execute).
				gapID, _ := event.Result.Metadata["gap_id"].(string)
				gapDesc, _ := event.Result.Metadata["description"].(string)
				result = map[string]any{
					"type":        "capability_gap",
					"gapId":       gapID,
					"description": gapDesc,
				}
			case agent.EventDone:
				result = map[string]any{"type": "done"}
			case agent.EventError:
				result = map[string]any{"type": "error", "message": event.Error.Error()}
			case agent.EventAborted:
				result = map[string]any{"type": "aborted"}
			case agent.EventDecision:
				// DD-2-5: decide-stage results; not terminal.
				result = map[string]any{"type": "decision", "decisions": event.Decisions}
			}
			// An event type this handler doesn't render (e.g. a decide-stage
			// EventDecision before DD-2-5 maps it) is skipped, never sent
			// as a null result.
			if result == nil || connLost {
				continue
			}
			if err := conn.WriteJSON(JSONRPCResponse{
				JSONRPC: "2.0",
				Result:  result,
				ID:      req.ID,
			}); err != nil {
				slog.Error("websocket write error, dropping remaining events for this run", "error", err)
				connLost = true
			}
		}
	}()
}

func (h *WebSocketHandler) handleChatAbort(conn *websocket.Conn, req JSONRPCRequest) {
	h.mu.RLock()
	cancel, ok := h.activeRuns[conn]
	h.mu.RUnlock()

	if ok {
		cancel()
	}

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"ok": true},
		ID:      req.ID,
	})
}

type chatConfirmParams struct {
	ProposalID string `json:"proposalId"`
	Confirm    bool   `json:"confirm"`
	// SourceIds (Task 3, CR-diagnose-error-session-2026-09-08.md §4.5
	// follow-on): the CLIENT's already-known scope for a folder/scope chat
	// confirmation -- e.g. LibraryChat.tsx's resolveFolderScope() result.
	// Optional; empty for note chat and corpus chat, where there is either
	// exactly one source or deliberately no scope. When present, it wins
	// over any source_id the model's propose_capability arguments carried
	// -- R1's whole thesis is "don't trust the small model to enumerate or
	// preserve a scope it was handed," so a passage_set retrieval scoped by
	// a folder chat MUST be scoped by what the client already resolved, not
	// by whatever the model chose to echo back into its proposal.
	SourceIds []string `json:"sourceIds"`
}

// capabilityScopeListing is the subset of GET /capabilities' response this
// file needs -- just enough to learn a capability's input.scope before
// deciding how to build the run body. Kept separate from
// internal/tools/capability_proposal.go's own listing struct: different
// package, and this one only needs the scope field, not runnable/status.
type capabilityScopeListing struct {
	Capabilities []struct {
		Name  string `json:"name"`
		Input struct {
			Scope string `json:"scope"`
		} `json:"input"`
	} `json:"capabilities"`
}

// lookupCapabilityScope fetches the live registry and returns the named
// capability's input.scope ("source", "passage_set", or "answer"). Returns
// "" with no error if the capability isn't found or the registry is
// unreachable -- callers fall back to the original raw-forward behavior in
// that case, since the run route enforces its own body-shape requirements
// regardless of what this lookup returns.
func (h *WebSocketHandler) lookupCapabilityScope(ctx context.Context, baseURL, apiKey, name string) (string, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, baseURL+"/capabilities", nil)
	if err != nil {
		return "", err
	}
	if apiKey != "" {
		req.Header.Set("X-API-Key", apiKey)
	}
	resp, err := h.httpClient.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	if resp.StatusCode != http.StatusOK {
		return "", fmt.Errorf("capability registry returned %d", resp.StatusCode)
	}
	var listing capabilityScopeListing
	if err := json.Unmarshal(body, &listing); err != nil {
		return "", err
	}
	for _, c := range listing.Capabilities {
		if c.Name == name {
			return c.Input.Scope, nil
		}
	}
	return "", nil
}

// retrievePassages calls media-worker's own /retrieve route -- the same
// call Capabilities.tsx's operator UI makes client-side before running a
// passage_set capability (ckoRetrieve(question, {sourceId, n:8})). Doing it
// here, server-side, is what closes CR-chat-invocation-findings-2026-09-06
// .md §2.2: propose_capability's arguments can carry a question (and
// optionally a source_id) but never retrieved passage content -- the model
// has no chunk objects to copy into a tool call. This is the one place
// that turns a question into passages before forwarding to the run route.
//
// sourceIDs (Task 3, plural): 0 elements = corpus-wide (today's note-scope
// "no source_id" and corpus-scope behavior, unchanged); 1 element = the
// note-scope case (a single model-emitted source_id, wrapped); >1 = a
// folder scope's resolved source-id set, which media-worker's /retrieve
// treats identically to a single id via the same `source_ids` array field
// (server.py's /retrieve route, P11-3/ADR-21) -- there is no separate
// server-side code path to keep in sync for the multi-id case.
func (h *WebSocketHandler) retrievePassages(ctx context.Context, baseURL, apiKey, question string, sourceIDs []string) ([]json.RawMessage, error) {
	payload := map[string]any{"q": question, "n": 8}
	if len(sourceIDs) > 0 {
		payload["source_ids"] = sourceIDs
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, baseURL+"/retrieve", bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	if apiKey != "" {
		req.Header.Set("X-API-Key", apiKey)
	}
	resp, err := h.httpClient.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	respBody, _ := io.ReadAll(resp.Body)
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("retrieve returned %d", resp.StatusCode)
	}
	var parsed struct {
		Results []json.RawMessage `json:"results"`
	}
	if err := json.Unmarshal(respBody, &parsed); err != nil {
		return nil, err
	}
	return parsed.Results, nil
}

// handleChatConfirm (P7-2, NITRO-CKO-BACKLOG.md; ADR-11) is the ONLY code
// path that can turn a capability proposal into an actual execution — it is
// never reachable from agent.Runtime.Run or from any tool's Execute. A
// proposal is single-use (deleted here on first use, confirm or deny) so it
// cannot be replayed. Unlike chat.send/handleChatSend, this does not start a
// new agent turn — the outcome is appended to the session as a plain message,
// which the model picks up naturally on the next chat.send via the existing
// assembleMessages history replay (internal/agent/context.go), so no
// duplicate turn-starting logic is needed here.
func (h *WebSocketHandler) handleChatConfirm(conn *websocket.Conn, req JSONRPCRequest) {
	var params chatConfirmParams
	if err := json.Unmarshal(req.Params, &params); err != nil || params.ProposalID == "" {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Invalid params"},
			ID:      req.ID,
		})
		return
	}

	h.mu.Lock()
	var proposal pendingProposal
	var ok bool
	if m, exists := h.activeProposals[conn]; exists {
		proposal, ok = m[params.ProposalID]
		delete(m, params.ProposalID)
	}
	h.mu.Unlock()

	if !ok {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "unknown or already-resolved proposal"},
			ID:      req.ID,
		})
		return
	}

	sess, err := h.sessionStore.Load(proposal.AgentID, proposal.SessionKey)
	if err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Session error: " + err.Error()},
			ID:      req.ID,
		})
		return
	}

	if !params.Confirm {
		sess.Append(session.UserMessageEntry(fmt.Sprintf(
			"[The user declined the proposed capability %q (proposal %s). It did not run.]",
			proposal.Name, params.ProposalID)))
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Result:  map[string]any{"ok": true, "executed": false},
			ID:      req.ID,
		})
		return
	}

	h.mu.RLock()
	baseURL, apiKey := h.capabilitiesURL, h.capabilitiesAPIKey
	h.mu.RUnlock()

	ctx := context.Background()
	scope, scopeErr := h.lookupCapabilityScope(ctx, baseURL, apiKey, proposal.Name)
	if scopeErr != nil {
		scope = "" // registry unreachable -- fall through to raw-forward below
	}

	var args map[string]any
	_ = json.Unmarshal(proposal.Arguments, &args)

	var body json.RawMessage
	switch scope {
	case "answer":
		// No established path retrieves "the passages a specific answer was
		// grounded on" from a bare proposal -- claim_verify is the only
		// thing that reaches this scope today, and it reuses passages
		// already in memory from the same chat turn (noteChat.ts's
		// maybeVerifyClaims), which propose_capability has no access to.
		// Even the operator UI (Capabilities.tsx) refuses to trial-run this
		// scope. Fail clearly instead of forwarding a body the run route
		// will 400 on (CR-chat-invocation-findings-2026-09-06.md §2.2/§2.4).
		sess.Append(session.UserMessageEntry(fmt.Sprintf(
			"[Confirmed capability %q (proposal %s), but 'answer'-scoped capabilities cannot "+
				"be run from chat confirmation yet -- this needs dedicated support that does "+
				"not exist. Nothing was run.]", proposal.Name, params.ProposalID)))
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Result: map[string]any{"ok": true, "executed": false,
				"error": "answer-scoped capabilities are not runnable via chat confirmation"},
			ID: req.ID,
		})
		return
	case "passage_set":
		question, _ := args["question"].(string)
		if question == "" {
			sess.Append(session.UserMessageEntry(fmt.Sprintf(
				"[Confirmed capability %q (proposal %s), but no question was supplied to "+
					"retrieve passages against. Nothing was run.]", proposal.Name, params.ProposalID)))
			writeJSON(conn, JSONRPCResponse{
				JSONRPC: "2.0",
				Result:  map[string]any{"ok": true, "executed": false, "error": "missing_question"},
				ID:      req.ID,
			})
			return
		}
		// Task 3 (scope-fidelity fix): the client-supplied scope always
		// wins when present -- a folder chat confirmation carries the
		// resolved source-id SET, and trusting it instead of the model's
		// own arguments is what prevents retrieval falling through to
		// corpus-wide and leaking outside the folder (the R1 scope
		// contract). Falls back to the model-emitted scalar source_id
		// (note chat's existing, unchanged shape) only when the client
		// didn't supply a scope at all.
		sourceIDs := params.SourceIds
		if len(sourceIDs) == 0 {
			if sourceID, _ := args["source_id"].(string); sourceID != "" {
				sourceIDs = []string{sourceID}
			}
		}
		passages, err := h.retrievePassages(ctx, baseURL, apiKey, question, sourceIDs)
		if err != nil {
			sess.Append(session.UserMessageEntry(fmt.Sprintf(
				"[Confirmed capability %q (proposal %s), but retrieving passages failed: %v.]",
				proposal.Name, params.ProposalID, err)))
			writeJSON(conn, JSONRPCResponse{
				JSONRPC: "2.0",
				Result:  map[string]any{"ok": true, "executed": false, "error": err.Error()},
				ID:      req.ID,
			})
			return
		}
		if len(passages) == 0 {
			sess.Append(session.UserMessageEntry(fmt.Sprintf(
				"[Confirmed capability %q (proposal %s), but retrieval found no passages for "+
					"%q. Nothing was run.]", proposal.Name, params.ProposalID, question)))
			writeJSON(conn, JSONRPCResponse{
				JSONRPC: "2.0",
				Result:  map[string]any{"ok": true, "executed": false, "error": "missing_passages"},
				ID:      req.ID,
			})
			return
		}
		body, _ = json.Marshal(map[string]any{"passages": passages, "question": question})
	default: // "source", unknown, or lookup failed -- original raw-forward behavior
		body = proposal.Arguments
		if len(body) == 0 {
			body = json.RawMessage(`{}`)
		}
	}

	httpReq, err := http.NewRequestWithContext(ctx, http.MethodPost,
		baseURL+"/capabilities/"+proposal.Name+"/run", bytes.NewReader(body))
	if err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "build request: " + err.Error()},
			ID:      req.ID,
		})
		return
	}
	httpReq.Header.Set("Content-Type", "application/json")
	if apiKey != "" {
		httpReq.Header.Set("X-API-Key", apiKey)
	}

	resp, err := h.httpClient.Do(httpReq)
	if err != nil {
		sess.Append(session.UserMessageEntry(fmt.Sprintf(
			"[Confirmed capability %q (proposal %s), but it failed to reach media-worker: %v.]",
			proposal.Name, params.ProposalID, err)))
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Result:  map[string]any{"ok": true, "executed": false, "error": err.Error()},
			ID:      req.ID,
		})
		return
	}
	defer resp.Body.Close()
	respBody, _ := io.ReadAll(resp.Body)

	sess.Append(session.UserMessageEntry(fmt.Sprintf(
		"[The user confirmed the proposed capability %q (proposal %s). media-worker responded %d: %s]",
		proposal.Name, params.ProposalID, resp.StatusCode, string(respBody))))

	// §2.4: `executed` used to be hardcoded true for any response that made
	// it back over HTTP, so a 400 (e.g. missing_passages) looked identical
	// to a 202 to the frontend -- the chat UI showed "Confirmed — running."
	// on a run that had already failed. The run route's only success code
	// is 202; anything else means nothing was actually queued.
	executed := resp.StatusCode == http.StatusAccepted

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result: map[string]any{
			"ok": true, "executed": executed,
			"status": resp.StatusCode, "result": json.RawMessage(respBody),
		},
		ID: req.ID,
	})
}

func (h *WebSocketHandler) handleAgentStatus(conn *websocket.Conn, req JSONRPCRequest) {
	h.mu.RLock()
	agents := h.config.Agents.List
	h.mu.RUnlock()

	var statuses []map[string]any
	for _, a := range agents {
		statuses = append(statuses, map[string]any{
			"id":        a.ID,
			"name":      a.Name,
			"model":     a.Model,
			"workspace": a.Workspace,
		})
	}

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"agents": statuses},
		ID:      req.ID,
	})
}

func (h *WebSocketHandler) handleSessionList(conn *websocket.Conn, req JSONRPCRequest) {
	var params sessionParams
	if err := json.Unmarshal(req.Params, &params); err != nil {
		params.AgentID = "default"
	}
	if params.AgentID == "" {
		params.AgentID = "default"
	}

	sessions, err := h.sessionStore.List(params.AgentID)
	if err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "List sessions error: " + err.Error()},
			ID:      req.ID,
		})
		return
	}

	// Determine active session key for this connection+agent
	h.mu.RLock()
	activeKey := "ws_default"
	if m, ok := h.activeSessionKeys[conn]; ok {
		if k, ok := m[params.AgentID]; ok {
			activeKey = k
		}
	}
	h.mu.RUnlock()

	var result []map[string]any
	for _, s := range sessions {
		result = append(result, map[string]any{
			"key":          s.Key,
			"entryCount":   s.EntryCount,
			"createdAt":    s.CreatedAt.Unix(),
			"lastActivity": s.LastActivity.Unix(),
			"active":       s.Key == activeKey,
		})
	}

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"sessions": result},
		ID:      req.ID,
	})
}

type sessionNewParams struct {
	AgentID string `json:"agentId"`
	Name    string `json:"name"`
}

func (h *WebSocketHandler) handleSessionNew(conn *websocket.Conn, req JSONRPCRequest) {
	var params sessionNewParams
	if err := json.Unmarshal(req.Params, &params); err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Invalid params"},
			ID:      req.ID,
		})
		return
	}
	if params.AgentID == "" {
		params.AgentID = "default"
	}
	if params.Name == "" {
		params.Name = time.Now().Format("20060102-150405")
	}

	sessionKey := "ws_" + params.Name
	if h.sessionStore.Exists(params.AgentID, sessionKey) {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Session already exists: " + sessionKey},
			ID:      req.ID,
		})
		return
	}

	// Create the session file on disk so it appears in List
	if err := h.sessionStore.Create(params.AgentID, sessionKey); err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Create session error: " + err.Error()},
			ID:      req.ID,
		})
		return
	}

	// Set as active for this connection
	h.mu.Lock()
	if h.activeSessionKeys[conn] == nil {
		h.activeSessionKeys[conn] = make(map[string]string)
	}
	h.activeSessionKeys[conn][params.AgentID] = sessionKey
	h.mu.Unlock()

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"sessionKey": sessionKey},
		ID:      req.ID,
	})
}

type sessionSwitchParams struct {
	AgentID    string `json:"agentId"`
	SessionKey string `json:"sessionKey"`
}

func (h *WebSocketHandler) handleSessionSwitch(conn *websocket.Conn, req JSONRPCRequest) {
	var params sessionSwitchParams
	if err := json.Unmarshal(req.Params, &params); err != nil || params.SessionKey == "" {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Invalid params: sessionKey required"},
			ID:      req.ID,
		})
		return
	}
	if params.AgentID == "" {
		params.AgentID = "default"
	}

	// Verify session exists (or it's a new one — Load creates if missing)
	h.mu.Lock()
	if h.activeSessionKeys[conn] == nil {
		h.activeSessionKeys[conn] = make(map[string]string)
	}
	h.activeSessionKeys[conn][params.AgentID] = params.SessionKey
	h.mu.Unlock()

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"sessionKey": params.SessionKey},
		ID:      req.ID,
	})
}

type sessionParams struct {
	AgentID    string `json:"agentId"`
	SessionKey string `json:"sessionKey,omitempty"`
}

func (h *WebSocketHandler) handleSessionHistory(conn *websocket.Conn, req JSONRPCRequest) {
	var params sessionParams
	if err := json.Unmarshal(req.Params, &params); err != nil {
		params.AgentID = "default"
	}
	if params.AgentID == "" {
		params.AgentID = "default"
	}

	// Resolve session key
	sessionKey := params.SessionKey
	if sessionKey == "" {
		h.mu.RLock()
		if m, ok := h.activeSessionKeys[conn]; ok {
			sessionKey = m[params.AgentID]
		}
		h.mu.RUnlock()
	}
	if sessionKey == "" {
		sessionKey = "ws_default"
	}

	sess, err := h.sessionStore.Load(params.AgentID, sessionKey)
	if err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Session load error: " + err.Error()},
			ID:      req.ID,
		})
		return
	}

	history := sess.History()
	var entries []map[string]any

	for _, entry := range history {
		switch entry.Type {
		case session.EntryTypeMessage:
			var msg session.MessageData
			if err := json.Unmarshal(entry.Data, &msg); err != nil {
				continue
			}
			entries = append(entries, map[string]any{
				"type": "message",
				"role": entry.Role,
				"text": msg.Text,
			})
		case session.EntryTypeToolCall:
			var tc session.ToolCallData
			if err := json.Unmarshal(entry.Data, &tc); err != nil {
				continue
			}
			entries = append(entries, map[string]any{
				"type":  "tool_call",
				"tool":  tc.Tool,
				"id":    tc.ID,
				"input": tc.Input,
			})
		case session.EntryTypeToolResult:
			var tr session.ToolResultData
			if err := json.Unmarshal(entry.Data, &tr); err != nil {
				continue
			}
			e := map[string]any{
				"type":         "tool_result",
				"tool_call_id": tr.ToolCallID,
				"output":       tr.Output,
				"error":        tr.Error,
			}
			if len(tr.Images) > 0 {
				var imgs []map[string]string
				for _, img := range tr.Images {
					imgs = append(imgs, map[string]string{
						"mimeType": img.MimeType,
						"data":     img.Data, // already base64
					})
				}
				e["images"] = imgs
			}
			entries = append(entries, e)
		case session.EntryTypeMeta:
			// Skip compaction summaries — internal
		}
	}

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"entries": entries},
		ID:      req.ID,
	})
}

func (h *WebSocketHandler) handleSessionClear(conn *websocket.Conn, req JSONRPCRequest) {
	var params sessionParams
	if err := json.Unmarshal(req.Params, &params); err != nil {
		params.AgentID = "default"
	}
	if params.AgentID == "" {
		params.AgentID = "default"
	}

	// Resolve session key
	sessionKey := params.SessionKey
	if sessionKey == "" {
		h.mu.RLock()
		if m, ok := h.activeSessionKeys[conn]; ok {
			sessionKey = m[params.AgentID]
		}
		h.mu.RUnlock()
	}
	if sessionKey == "" {
		sessionKey = "ws_default"
	}

	if err := h.sessionStore.Delete(params.AgentID, sessionKey); err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Delete error: " + err.Error()},
			ID:      req.ID,
		})
		return
	}

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"ok": true},
		ID:      req.ID,
	})
}

// jobs.* handlers

type jobNameParams struct {
	Name string `json:"name"`
}

type jobUpdateParams struct {
	Name     string `json:"name"`
	Schedule string `json:"schedule"`
}

func (h *WebSocketHandler) handleJobsList(conn *websocket.Conn, req JSONRPCRequest) {
	h.mu.RLock()
	js := h.jobScheduler
	h.mu.RUnlock()

	if js == nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Job scheduler not available"},
			ID:      req.ID,
		})
		return
	}

	jobs := js.ListJobs()
	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"jobs": jobs},
		ID:      req.ID,
	})
}

func (h *WebSocketHandler) handleJobsPause(conn *websocket.Conn, req JSONRPCRequest) {
	h.mu.RLock()
	js := h.jobScheduler
	h.mu.RUnlock()

	if js == nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Job scheduler not available"},
			ID:      req.ID,
		})
		return
	}

	var params jobNameParams
	if err := json.Unmarshal(req.Params, &params); err != nil || params.Name == "" {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Invalid params: name required"},
			ID:      req.ID,
		})
		return
	}

	if err := js.PauseJob(params.Name); err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": err.Error()},
			ID:      req.ID,
		})
		return
	}

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"ok": true},
		ID:      req.ID,
	})
}

func (h *WebSocketHandler) handleJobsResume(conn *websocket.Conn, req JSONRPCRequest) {
	h.mu.RLock()
	js := h.jobScheduler
	h.mu.RUnlock()

	if js == nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Job scheduler not available"},
			ID:      req.ID,
		})
		return
	}

	var params jobNameParams
	if err := json.Unmarshal(req.Params, &params); err != nil || params.Name == "" {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Invalid params: name required"},
			ID:      req.ID,
		})
		return
	}

	if err := js.ResumeJob(params.Name); err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": err.Error()},
			ID:      req.ID,
		})
		return
	}

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"ok": true},
		ID:      req.ID,
	})
}

func (h *WebSocketHandler) handleJobsRemove(conn *websocket.Conn, req JSONRPCRequest) {
	h.mu.RLock()
	js := h.jobScheduler
	h.mu.RUnlock()

	if js == nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Job scheduler not available"},
			ID:      req.ID,
		})
		return
	}

	var params jobNameParams
	if err := json.Unmarshal(req.Params, &params); err != nil || params.Name == "" {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Invalid params: name required"},
			ID:      req.ID,
		})
		return
	}

	if err := js.RemoveJob(params.Name); err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": err.Error()},
			ID:      req.ID,
		})
		return
	}

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"ok": true},
		ID:      req.ID,
	})
}

func (h *WebSocketHandler) handleJobsUpdate(conn *websocket.Conn, req JSONRPCRequest) {
	h.mu.RLock()
	js := h.jobScheduler
	h.mu.RUnlock()

	if js == nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": "Job scheduler not available"},
			ID:      req.ID,
		})
		return
	}

	var params jobUpdateParams
	if err := json.Unmarshal(req.Params, &params); err != nil || params.Name == "" || params.Schedule == "" {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32602, "message": "Invalid params: name and schedule required"},
			ID:      req.ID,
		})
		return
	}

	if err := js.UpdateJobSchedule(params.Name, params.Schedule); err != nil {
		writeJSON(conn, JSONRPCResponse{
			JSONRPC: "2.0",
			Error:   map[string]any{"code": -32603, "message": err.Error()},
			ID:      req.ID,
		})
		return
	}

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result:  map[string]any{"ok": true},
		ID:      req.ID,
	})
}

func writeJSON(conn *websocket.Conn, v any) {
	if err := conn.WriteJSON(v); err != nil {
		slog.Error("websocket write error", "error", err)
	}
}
