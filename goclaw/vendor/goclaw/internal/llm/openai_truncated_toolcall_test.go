package llm

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

// Regression test for the live incident diagnosed 2026-08-17: a streamed
// completion whose tool call is still being generated when it hits the
// server's token cap reports FinishReasonLength (never "tool_calls" or
// "stop"). Before this fix, ChatStream only flushed an accumulated tool
// call inside the FinishReasonToolCalls/FinishReasonStop branch, so a
// length-truncated call was silently discarded -- the turn ended in a bare
// EventDone with no text and no tool call at all, which the caller cannot
// tell apart from "the model chose to say nothing." Observed live as
// tokens visibly generating (GPU busy) followed by no response whatsoever
// in a folder-scoped chat.
func TestChatStream_FlushesToolCallOnLengthTruncation(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "text/event-stream")
		w.WriteHeader(http.StatusOK)
		flusher := w.(http.Flusher)

		chunks := []string{
			// Tool call starts: name arrives, id arrives.
			`{"id":"1","object":"chat.completion.chunk","created":1,"model":"local-model","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","function":{"name":"retrieve.sh","arguments":""}}]},"finish_reason":null}]}`,
			// Arguments stream in, never completing a valid JSON object.
			`{"id":"1","object":"chat.completion.chunk","created":1,"model":"local-model","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{\"command\": \"retrieve.sh"}}]},"finish_reason":null}]}`,
			`{"id":"1","object":"chat.completion.chunk","created":1,"model":"local-model","choices":[{"index":0,"delta":{"tool_calls":[{"index":0,"function":{"arguments":" \\\"main concepts\\\" \\\"src1,src2"}}]},"finish_reason":null}]}`,
			// Stream ends via length, mid-argument -- never "tool_calls"/"stop".
			`{"id":"1","object":"chat.completion.chunk","created":1,"model":"local-model","choices":[{"index":0,"delta":{},"finish_reason":"length"}]}`,
		}

		for _, c := range chunks {
			fmt.Fprintf(w, "data: %s\n\n", c)
			flusher.Flush()
		}
		fmt.Fprint(w, "data: [DONE]\n\n")
		flusher.Flush()
	}))
	defer server.Close()

	p := NewOpenAIProvider("test-key", server.URL+"/v1")

	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()

	events, err := p.ChatStream(ctx, ChatRequest{
		Model:    "local-model",
		Messages: []Message{{Role: "user", Content: "main concepts"}},
	})
	require.NoError(t, err)

	var gotToolCallDone bool
	var gotDone bool
	var toolCallName string
	var toolCallInput string

	for ev := range events {
		switch ev.Type {
		case EventToolCallDone:
			gotToolCallDone = true
			require.NotNil(t, ev.ToolCall)
			toolCallName = ev.ToolCall.Name
			toolCallInput = string(ev.ToolCall.Input)
		case EventDone:
			gotDone = true
		case EventError:
			t.Fatalf("unexpected EventError: %v", ev.Error)
		}
	}

	assert.True(t, gotDone, "stream must still terminate in EventDone")
	assert.True(t, gotToolCallDone,
		"a length-truncated tool call must be flushed as EventToolCallDone instead of silently discarded")
	assert.Equal(t, "retrieve.sh", toolCallName)
	assert.NotEmpty(t, toolCallInput, "flushed tool call must carry whatever arguments were accumulated")
}
