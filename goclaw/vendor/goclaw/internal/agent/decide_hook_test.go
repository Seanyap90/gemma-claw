package agent

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/sausheong/goclaw/internal/config"
	"github.com/sausheong/goclaw/internal/decide"
	"github.com/sausheong/goclaw/internal/llm"
	"github.com/sausheong/goclaw/internal/session"
	"github.com/sausheong/goclaw/internal/tools"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

// recordingLLM returns successive canned responses and records every request.
type recordingLLM struct {
	mu        sync.Mutex
	responses [][]llm.ChatEvent
	reqs      []llm.ChatRequest
}

func (m *recordingLLM) ChatStream(ctx context.Context, req llm.ChatRequest) (<-chan llm.ChatEvent, error) {
	m.mu.Lock()
	idx := len(m.reqs)
	m.reqs = append(m.reqs, req)
	m.mu.Unlock()
	if idx >= len(m.responses) {
		idx = len(m.responses) - 1
	}
	ch := make(chan llm.ChatEvent, len(m.responses[idx]))
	for _, e := range m.responses[idx] {
		ch <- e
	}
	close(ch)
	return ch, nil
}

func (m *recordingLLM) Models() []llm.ModelInfo { return nil }

func textReply(s string) []llm.ChatEvent {
	return []llm.ChatEvent{{Type: llm.EventTextDelta, Text: s}, {Type: llm.EventDone}}
}

// mediaStub plays media-worker: /v1/systemone answers every question, and
// /provider returns an evidence block. Requests are recorded with arrival times.
type mediaStub struct {
	mu        sync.Mutex
	states    []string
	at        []time.Time
	asyncWait time.Duration
	fail      bool
	evidence  string
}

func (m *mediaStub) server(t *testing.T) *httptest.Server {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if m.fail {
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		if r.URL.Path == "/provider" {
			json.NewEncoder(w).Encode(map[string]string{"evidence_block": m.evidence})
			return
		}
		var body struct {
			State     string `json:"state"`
			Questions []struct {
				ID   string `json:"id"`
				Kind string `json:"kind"`
			} `json:"questions"`
		}
		json.NewDecoder(r.Body).Decode(&body)
		m.mu.Lock()
		m.states = append(m.states, body.State)
		m.at = append(m.at, time.Now())
		m.mu.Unlock()
		if strings.HasPrefix(body.State, "Retrieved passages") && m.asyncWait > 0 {
			select {
			case <-time.After(m.asyncWait):
			case <-r.Context().Done():
				return
			}
		}
		ds := []map[string]any{}
		for _, q := range body.Questions {
			ds = append(ds, map[string]any{"id": q.ID, "kind": q.Kind, "answer": q.ID + "-ok"})
		}
		json.NewEncoder(w).Encode(map[string]any{"decisions": ds})
	}))
	t.Cleanup(srv.Close)
	return srv
}

var hookCfg = config.DecideConfig{
	Enabled:  true,
	BudgetMS: 1000, AsyncGraceMS: 200,
	SyncQuestions: []config.DecideQuestion{{ID: "intent", Kind: "choice", Text: "q",
		Options: []config.DecideOption{{Key: "a", Text: "a"}, {Key: "b", Text: "b"}}, State: "question"}},
	AsyncQuestions: []config.DecideQuestion{{ID: "sufficient", Kind: "noul", Text: "s", State: "passages"}},
}

var hookGrounding = &decide.Grounding{ConversationKey: "c", Scope: "note", Question: "why?",
	Passages: []decide.Passage{{SourceID: "s", ChunkIndex: 1, Text: "p"}}}

func runCollect(t *testing.T, rt *Runtime) []AgentEvent {
	t.Helper()
	ch, err := rt.Run(context.Background(), "why?", nil)
	require.NoError(t, err)
	var evs []AgentEvent
	for e := range ch {
		evs = append(evs, e)
	}
	return evs
}

func newRT(ws string, l llm.LLMProvider, reg tools.Executor) *Runtime {
	return &Runtime{LLM: l, Tools: reg, Session: session.NewSession("a", "k"), Model: "m",
		Workspace: ws, MaxTurns: 5}
}

// I-DD5: with decide off, or on but contributing nothing, the model request
// is byte-identical to a runtime without the stage.
func TestDecideGoldenRequestUnchanged(t *testing.T) {
	ws := t.TempDir()
	reqJSON := func(mut func(*Runtime)) string {
		l := &recordingLLM{responses: [][]llm.ChatEvent{textReply("hi")}}
		rt := newRT(ws, l, tools.NewRegistry())
		mut(rt)
		runCollect(t, rt)
		b, err := json.Marshal(l.reqs)
		require.NoError(t, err)
		return string(b)
	}
	failing := &mediaStub{fail: true}
	srv := failing.server(t)
	cfgWithProvider := hookCfg
	cfgWithProvider.ContextProviders = []string{srv.URL + "/provider"}

	golden := reqJSON(func(*Runtime) {})
	assert.Equal(t, golden, reqJSON(func(r *Runtime) { r.Decide = decide.NewStage(&hookCfg, srv.URL, "") }),
		"stage set, no grounding")
	assert.Equal(t, golden, reqJSON(func(r *Runtime) { r.Grounding = hookGrounding }),
		"grounding set, no stage")
	assert.Equal(t, golden, reqJSON(func(r *Runtime) {
		r.Decide = decide.NewStage(&cfgWithProvider, srv.URL, "")
		r.Grounding = hookGrounding
	}), "stage on, media-worker failing")
}

func TestDecideEvidenceAndEventOrder(t *testing.T) {
	ms := &mediaStub{evidence: "EVIDENCE"}
	srv := ms.server(t)
	cfg := hookCfg
	cfg.ContextProviders = []string{srv.URL + "/provider"}
	l := &recordingLLM{responses: [][]llm.ChatEvent{textReply("answer")}}
	rt := newRT(t.TempDir(), l, tools.NewRegistry())
	rt.Decide, rt.Grounding = decide.NewStage(&cfg, srv.URL, ""), hookGrounding

	evs := runCollect(t, rt)
	var kinds []EventType
	for _, e := range evs {
		kinds = append(kinds, e.Type)
	}
	assert.Equal(t, []EventType{EventDecision, EventTextDelta, EventDecision, EventDone}, kinds)
	assert.Equal(t, "intent", evs[0].Decisions[0].ID)
	assert.Equal(t, "sufficient", evs[2].Decisions[0].ID)
	require.Len(t, l.reqs, 1)
	last := l.reqs[0].Messages[len(l.reqs[0].Messages)-1]
	assert.Equal(t, "user", last.Role)
	assert.Equal(t, "why?\n\nEVIDENCE", last.Content, "evidence goes at the end of the current user message")
	assert.NotContains(t, l.reqs[0].SystemPrompt, "EVIDENCE", "not in the system prompt (ADR-DD3 amended)")
	for _, e := range rt.Session.History() {
		assert.NotContains(t, string(e.Data), "EVIDENCE", "the block is never persisted to the session")
	}
}

// I-DD11: H1 runs once per user message even across tool-loop iterations,
// and every iteration's prompt carries the same evidence block.
func TestDecideOncePerMessageUnderToolLoop(t *testing.T) {
	ms := &mediaStub{evidence: "EVIDENCE"}
	srv := ms.server(t)
	cfg := hookCfg
	cfg.ContextProviders = []string{srv.URL + "/provider"}
	reg := tools.NewRegistry()
	reg.Register(&mockTool{name: "probe", output: "ok"})
	l := &recordingLLM{responses: [][]llm.ChatEvent{
		{{Type: llm.EventToolCallDone, ToolCall: &llm.ToolCall{ID: "t1", Name: "probe", Input: json.RawMessage(`{}`)}}, {Type: llm.EventDone}},
		{{Type: llm.EventToolCallDone, ToolCall: &llm.ToolCall{ID: "t2", Name: "probe", Input: json.RawMessage(`{}`)}}, {Type: llm.EventDone}},
		textReply("final"),
	}}
	rt := newRT(t.TempDir(), l, reg)
	rt.Decide, rt.Grounding = decide.NewStage(&cfg, srv.URL, ""), hookGrounding
	runCollect(t, rt)

	require.Len(t, l.reqs, 3)
	syncCalls := 0
	for _, s := range ms.states {
		if strings.HasPrefix(s, "Learner message") {
			syncCalls++
		}
	}
	assert.Equal(t, 1, syncCalls, "sync questions must run once per message")
	assert.Len(t, ms.states, 2, "one sync + one async request in total")
	for _, r := range l.reqs {
		n := 0
		for _, m := range r.Messages {
			n += strings.Count(m.Content, "EVIDENCE")
			if m.Role == "user" && m.ToolCallID == "" && strings.HasPrefix(m.Content, "why?") {
				assert.Equal(t, "why?\n\nEVIDENCE", m.Content)
			}
		}
		assert.Equal(t, 1, n, "exactly one copy per request, on the current user message")
	}
}

func TestDecideAsyncNeverDelaysDoneBeyondGrace(t *testing.T) {
	ms := &mediaStub{asyncWait: 2 * time.Second}
	srv := ms.server(t)
	l := &recordingLLM{responses: [][]llm.ChatEvent{textReply("answer")}}
	rt := newRT(t.TempDir(), l, tools.NewRegistry())
	rt.Decide, rt.Grounding = decide.NewStage(&hookCfg, srv.URL, ""), hookGrounding

	ch, err := rt.Run(context.Background(), "why?", nil)
	require.NoError(t, err)
	var lastText, done time.Time
	var decisions int
	for e := range ch {
		switch e.Type {
		case EventTextDelta:
			lastText = time.Now()
		case EventDone:
			done = time.Now()
		case EventDecision:
			decisions++
		}
	}
	assert.Less(t, done.Sub(lastText), 450*time.Millisecond, "grace is 200ms")
	// The dropped request is cancelled when the run ends: the stub handler
	// returns early instead of holding the server for its full 2 s.
	t0 := time.Now()
	srv.Close()
	assert.Less(t, time.Since(t0), time.Second, "late async request must be cancelled")
	assert.Equal(t, 1, decisions, "only the sync decision; the late async one is dropped")
}

func TestDecideAsyncStartsAtFirstToken(t *testing.T) {
	ms := &mediaStub{}
	srv := ms.server(t)
	// No text at all (tool error path is not needed): a turn that never
	// produces a token never starts the async question.
	l := &recordingLLM{responses: [][]llm.ChatEvent{{{Type: llm.EventDone}}}}
	rt := newRT(t.TempDir(), l, tools.NewRegistry())
	rt.Decide, rt.Grounding = decide.NewStage(&hookCfg, srv.URL, ""), hookGrounding
	runCollect(t, rt)
	for _, s := range ms.states {
		assert.False(t, strings.HasPrefix(s, "Retrieved passages"), "async must wait for the first token")
	}
}

func TestAppendToCurrentUserMessageSkipsToolResultsAndOlderTurns(t *testing.T) {
	msgs := []llm.Message{
		{Role: "user", Content: "old question"},
		{Role: "assistant", Content: "old answer"},
		{Role: "user", Content: "new question"},
		{Role: "assistant", ToolCalls: []llm.ToolCall{{ID: "t1"}}},
		{Role: "user", ToolCallID: "t1", Content: "tool output"},
	}
	appendToCurrentUserMessage(msgs, "new question", "EV")
	assert.Equal(t, "old question", msgs[0].Content)
	assert.Equal(t, "new question\n\nEV", msgs[2].Content)
	assert.Equal(t, "tool output", msgs[4].Content)
}
