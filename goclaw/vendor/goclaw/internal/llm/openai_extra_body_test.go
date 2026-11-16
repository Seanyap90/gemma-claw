package llm

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
)

// captureServer records the JSON body of the first chat-completions request and
// answers with a minimal SSE stream so ChatStream completes.
func captureServer(t *testing.T, got *map[string]any) *httptest.Server {
	t.Helper()
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		raw, _ := io.ReadAll(r.Body)
		if err := json.Unmarshal(raw, got); err != nil {
			t.Errorf("server got non-JSON body: %v", err)
		}
		w.Header().Set("Content-Type", "text/event-stream")
		io.WriteString(w, "data: {\"id\":\"x\",\"object\":\"chat.completion.chunk\",\"choices\":[{\"index\":0,\"delta\":{\"content\":\"ok\"},\"finish_reason\":\"stop\"}]}\n\n")
		io.WriteString(w, "data: [DONE]\n\n")
	}))
}

func drain(t *testing.T, p *OpenAIProvider) {
	t.Helper()
	ch, err := p.ChatStream(context.Background(), ChatRequest{Model: "m", Messages: []Message{{Role: "user", Content: "hi"}}, Temperature: 0.3})
	if err != nil {
		t.Fatalf("ChatStream: %v", err)
	}
	for range ch {
	}
}

func TestExtraBodyMergedIntoChatRequest(t *testing.T) {
	var got map[string]any
	srv := captureServer(t, &got)
	defer srv.Close()
	p := NewOpenAIProviderWithExtraBody("k", srv.URL+"/v1", map[string]any{
		"dry_multiplier": 0.0, "repeat_penalty": 1.0,
		"model": "must-not-override", // keys the request already sets win
	})
	drain(t, p)
	if got["dry_multiplier"] != 0.0 || got["repeat_penalty"] != 1.0 {
		t.Fatalf("extra body not merged: %v", got)
	}
	if got["model"] != "m" {
		t.Fatalf("extra body overrode a request key: model=%v", got["model"])
	}
	if got["stream"] != true || got["messages"] == nil {
		t.Fatalf("original request fields lost: %v", got)
	}
}

func TestEmptyExtraBodyIsPlainProvider(t *testing.T) {
	var got map[string]any
	srv := captureServer(t, &got)
	defer srv.Close()
	drain(t, NewOpenAIProviderWithExtraBody("k", srv.URL+"/v1", nil))
	if _, ok := got["dry_multiplier"]; ok {
		t.Fatalf("no extra body configured but dry_multiplier sent: %v", got)
	}
}
