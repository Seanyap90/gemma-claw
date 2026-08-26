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
			}
			if connLost {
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

	body := proposal.Arguments
	if len(body) == 0 {
		body = json.RawMessage(`{}`)
	}
	httpReq, err := http.NewRequestWithContext(context.Background(), http.MethodPost,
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

	writeJSON(conn, JSONRPCResponse{
		JSONRPC: "2.0",
		Result: map[string]any{
			"ok": true, "executed": true,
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
