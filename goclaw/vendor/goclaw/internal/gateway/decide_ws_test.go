package gateway

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/gorilla/websocket"
	"github.com/sausheong/goclaw/internal/config"
	"github.com/sausheong/goclaw/internal/llm"
	"github.com/sausheong/goclaw/internal/session"
	"github.com/sausheong/goclaw/internal/tools"
	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

type textLLM struct{}

func (textLLM) ChatStream(ctx context.Context, req llm.ChatRequest) (<-chan llm.ChatEvent, error) {
	ch := make(chan llm.ChatEvent, 2)
	ch <- llm.ChatEvent{Type: llm.EventTextDelta, Text: "answer"}
	ch <- llm.ChatEvent{Type: llm.EventDone}
	close(ch)
	return ch, nil
}
func (textLLM) Models() []llm.ModelInfo { return nil }

// decideWS starts a /ws server whose default agent may have decide enabled,
// against a media-worker stub that counts /v1/systemone calls.
func decideWS(t *testing.T, decideCfg *config.DecideConfig) (string, *int32) {
	t.Helper()
	var calls int32
	media := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		atomic.AddInt32(&calls, 1)
		var body struct {
			Questions []struct{ ID, Kind string } `json:"questions"`
		}
		json.NewDecoder(r.Body).Decode(&body)
		ds := []map[string]any{}
		for _, q := range body.Questions {
			ds = append(ds, map[string]any{"id": q.ID, "kind": q.Kind, "answer": "x", "calibrated": false})
		}
		json.NewEncoder(w).Encode(map[string]any{"decisions": ds})
	}))
	t.Cleanup(media.Close)

	cfg := config.DefaultConfig()
	cfg.Agents.List[0].Model = "mock/m"
	cfg.Agents.List[0].Workspace = t.TempDir()
	cfg.Agents.List[0].Decide = decideCfg
	h := NewWebSocketHandler(map[string]llm.LLMProvider{"mock": textLLM{}}, tools.NewRegistry(),
		session.NewStore(t.TempDir()), cfg)
	h.SetCapabilities(media.URL, "k")
	h.SetOriginChecker(func(*http.Request) bool { return true })
	srv := httptest.NewServer(http.HandlerFunc(h.Handle))
	t.Cleanup(srv.Close)
	return "ws" + strings.TrimPrefix(srv.URL, "http"), &calls
}

// chatSend sends one chat.send and returns every result's "type" in order.
func chatSend(t *testing.T, url string, params map[string]any) ([]string, []map[string]any) {
	t.Helper()
	c, _, err := websocket.DefaultDialer.Dial(url, nil)
	require.NoError(t, err)
	defer c.Close()
	require.NoError(t, c.WriteJSON(map[string]any{"jsonrpc": "2.0", "method": "chat.send", "params": params, "id": 1}))
	var types []string
	var results []map[string]any
	c.SetReadDeadline(time.Now().Add(5 * time.Second))
	for {
		var msg struct {
			Result map[string]any `json:"result"`
			Error  any            `json:"error"`
		}
		require.NoError(t, c.ReadJSON(&msg))
		require.Nil(t, msg.Error)
		require.NotNil(t, msg.Result, "a null result must never be sent")
		typ, _ := msg.Result["type"].(string)
		types = append(types, typ)
		results = append(results, msg.Result)
		if typ == "done" || typ == "error" || typ == "aborted" {
			return types, results
		}
	}
}

var wsDecide = &config.DecideConfig{Enabled: true, BudgetMS: 1000, AsyncGraceMS: 500,
	SyncQuestions: []config.DecideQuestion{{ID: "intent", Kind: "choice", Text: "q", State: "question",
		Options: []config.DecideOption{{Key: "a", Text: "a"}, {Key: "b", Text: "b"}}}},
	AsyncQuestions: []config.DecideQuestion{{ID: "sufficient", Kind: "noul", Text: "s", State: "passages"}}}

var wsGrounding = map[string]any{"conversationKey": "note-1", "scope": "note", "question": "why?",
	"passages": []map[string]any{{"source_id": "s", "chunk_index": 1, "text": "p"}}}

func TestWSDecisionEventsWithGrounding(t *testing.T) {
	url, calls := decideWS(t, wsDecide)
	types, results := chatSend(t, url, map[string]any{"text": "why?", "sessionKey": "note-1-1", "grounding": wsGrounding})
	assert.Equal(t, []string{"decision", "text_delta", "decision", "done"}, types)
	ds := results[0]["decisions"].([]any)
	assert.Equal(t, "intent", ds[0].(map[string]any)["id"])
	assert.Equal(t, int32(2), atomic.LoadInt32(calls))
}

// Old frontend -> new goclaw: no grounding field, so the stage is a no-op.
func TestWSNoGroundingIsUnchanged(t *testing.T) {
	url, calls := decideWS(t, wsDecide)
	types, _ := chatSend(t, url, map[string]any{"text": "why?", "sessionKey": "s-1"})
	assert.Equal(t, []string{"text_delta", "done"}, types)
	assert.Equal(t, int32(0), atomic.LoadInt32(calls))
}

// Grounding sent to an agent without decide enabled: ignored.
func TestWSGroundingIgnoredWhenDecideOff(t *testing.T) {
	for _, cfg := range []*config.DecideConfig{nil, {Enabled: false, SyncQuestions: wsDecide.SyncQuestions}} {
		url, calls := decideWS(t, cfg)
		types, _ := chatSend(t, url, map[string]any{"text": "why?", "sessionKey": "s-1", "grounding": wsGrounding})
		assert.Equal(t, []string{"text_delta", "done"}, types)
		assert.Equal(t, int32(0), atomic.LoadInt32(calls))
	}
}

// A realistic grounding payload (8 passages of ~4 KB) stays far below the
// 1 MB websocket read limit.
func TestWSGroundingPayloadSize(t *testing.T) {
	ps := make([]map[string]any, 8)
	for i := range ps {
		ps[i] = map[string]any{"source_id": "s", "chunk_index": i, "text": strings.Repeat("x", 4096)}
	}
	b, _ := json.Marshal(map[string]any{"jsonrpc": "2.0", "method": "chat.send", "id": 1, "params": map[string]any{
		"text": strings.Repeat("y", 40_000), "grounding": map[string]any{"conversationKey": "k", "scope": "note",
			"question": "q", "passages": ps}}})
	assert.Less(t, len(b), 200_000)
}
