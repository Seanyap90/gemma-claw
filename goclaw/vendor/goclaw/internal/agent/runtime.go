package agent

import (
	"context"
	"encoding/base64"
	"fmt"
	"log/slog"
	"strings"

	"github.com/sausheong/cortex"
	cortexadapter "github.com/sausheong/goclaw/internal/cortex"
	"github.com/sausheong/goclaw/internal/decide"
	"github.com/sausheong/goclaw/internal/llm"
	"github.com/sausheong/goclaw/internal/memory"
	"github.com/sausheong/goclaw/internal/session"
	"github.com/sausheong/goclaw/internal/skill"
	"github.com/sausheong/goclaw/internal/tools"
)

// EventType identifies the kind of agent event.
type EventType int

const (
	EventTextDelta EventType = iota
	EventToolCallStart
	EventToolResult
	EventDone
	EventError
	EventAborted
	// EventCapabilityProposal (P7-2, NITRO-CKO-BACKLOG.md; ADR-11) fires
	// instead of EventToolResult when a tool's result carries
	// Metadata["capability_proposal"] == true (see
	// tools.CapabilityProposalTool) — the agent turn still completes
	// normally (EventDone follows), but the gateway renders this
	// distinctly so a client never mistakes a capability proposal for an
	// ordinary tool result requiring no further action.
	EventCapabilityProposal
	// EventCapabilityGap (F-1, CR-SPEC §11, ADR-CR8) fires when a tool's
	// result carries capability_gap metadata — a structured request for a
	// capability that does not exist yet. The gateway renders a distinct UI
	// marker; nothing executes.
	EventCapabilityGap
	// EventDecision (DD-2-3, DD-SPEC ADR-DD8) carries decide-stage results:
	// once before the first model call (sync questions) and at most once
	// before EventDone (async questions). Only emitted when the turn has
	// grounding and the agent's decide stage is enabled.
	EventDecision
)

// AgentEvent is a single streaming event from the agent.
type AgentEvent struct {
	Type     EventType
	Text     string
	ToolCall *llm.ToolCall
	Result   *tools.ToolResult
	Error    error
	// Decisions is set on EventDecision only.
	Decisions []decide.Decision
}

// Runtime is the agent think-act loop.
type Runtime struct {
	LLM          llm.LLMProvider
	Tools        tools.Executor
	Session      *session.Session
	AgentID      string // agent identifier (e.g. "default", "coder")
	AgentName    string // human-readable name (e.g. "Assistant", "Coder")
	Model        string
	Workspace    string
	MaxTurns     int // safety limit for tool-use loops
	SystemPrompt string          // optional: inline system prompt (overrides IDENTITY.md)
	Skills       *skill.Loader   // optional: skill loader for selective injection
	Memory       *memory.Manager // optional: memory manager for context retrieval
	Cortex       *cortex.Cortex  // optional: Cortex knowledge graph for recall/ingest
	// Decide and Grounding (DD-2-3): the decide stage runs only when both are
	// set. With either nil the turn is byte-identical to before (I-DD5).
	Decide    *decide.Stage
	Grounding *decide.Grounding
}

// Run executes the agent loop for a user message, returning a channel of events.
// images is an optional slice of image attachments to include with the user message.
func (r *Runtime) Run(ctx context.Context, userMsg string, images []llm.ImageContent) (<-chan AgentEvent, error) {
	events := make(chan AgentEvent, 100)

	go func() {
		defer close(events)

		// Append user message to session (with optional images)
		if len(images) > 0 {
			var imgData []session.ImageData
			for _, img := range images {
				imgData = append(imgData, session.ImageData{
					MimeType: img.MimeType,
					Data:     base64.StdEncoding.EncodeToString(img.Data),
				})
			}
			r.Session.Append(session.UserMessageWithImagesEntry(userMsg, imgData))
		} else {
			r.Session.Append(session.UserMessageEntry(userMsg))
		}

		maxTurns := r.MaxTurns
		if maxTurns == 0 {
			maxTurns = 25
		}

		// DD-2-3 hook H1: the decide stage runs once per user message
		// (I-DD11) -- tool-loop iterations below reuse this result. Sync
		// questions + context providers run now, within the stage's budget;
		// the async questions start at the first answer token (operator
		// decision 2026-10-18, "option A": the long-state prefill then costs
		// a short mid-stream pause instead of time-to-first-token).
		decideOn := r.Decide != nil && r.Grounding != nil
		var decided decide.Result
		var asyncCh <-chan decide.Result
		// A dropped (late) async decision is cancelled when the run ends, so
		// it doesn't keep llama-server busy into the next turn.
		asyncCtx, asyncCancel := context.WithCancel(ctx)
		defer asyncCancel()
		if decideOn {
			decided = r.Decide.RunSync(ctx, *r.Grounding, userMsg)
			if len(decided.Decisions) > 0 {
				events <- AgentEvent{Type: EventDecision, Decisions: decided.Decisions}
			}
		}

		for turn := 0; turn < maxTurns; turn++ {
			// Check for cancellation at the top of each turn
			if ctx.Err() != nil {
				events <- AgentEvent{Type: EventAborted}
				return
			}

			// Assemble context with skills and memory
			systemPrompt := assembleSystemPrompt(r.Workspace, r.SystemPrompt, r.AgentID, r.AgentName, r.Tools.Names())

			// Inject relevant skills
			if r.Skills != nil {
				matched := r.Skills.MatchSkills(userMsg, 3)
				if extra := skill.FormatForPrompt(matched); extra != "" {
					systemPrompt += extra
				}
			}

			// Inject relevant memory
			if r.Memory != nil {
				memEntries := r.Memory.Search(userMsg, 8)
				if extra := memory.FormatForPrompt(memEntries); extra != "" {
					systemPrompt += extra
				}
			}

			// Inject Cortex knowledge graph context
			if r.Cortex != nil {
				systemPrompt += cortexadapter.CortexHint
				results, err := r.Cortex.Recall(ctx, userMsg, cortex.WithLimit(5))
				if err != nil {
					slog.Debug("cortex recall error", "error", err)
				} else if extra := cortexadapter.FormatResults(results); extra != "" {
					systemPrompt += extra
				}
			}

			history := r.Session.History()
			msgs := assembleMessages(history)

			// DD-3 (ADR-DD3 placement amended 2026-10-19): the evidence block
			// is appended to the CURRENT USER MESSAGE of this request, not
			// the system prompt. Measured live: with the R1 envelope in the
			// user message, E4B used system-prompt evidence 2/3 (asked for
			// state 0/9) vs 3/3 (9/9) when the block sat in the user turn.
			// `msgs` is rebuilt from the session every iteration, so the
			// block is never persisted (I-DD11: same block each iteration).
			// Empty block -> request byte-identical to before (I-DD5).
			if decided.EvidenceBlock != "" {
				appendToCurrentUserMessage(msgs, userMsg, decided.EvidenceBlock)
			}

			// Prune oversized tool results
			pruneToolResults(msgs, maxToolResultLen)

			toolDefs := r.Tools.ToolDefs()

			req := llm.ChatRequest{
				Model:        r.Model,
				Messages:     msgs,
				Tools:        toolDefs,
				MaxTokens:    8192,
				SystemPrompt: systemPrompt,
			}

			// Call LLM
			stream, err := r.LLM.ChatStream(ctx, req)
			if err != nil {
				events <- AgentEvent{Type: EventError, Error: fmt.Errorf("llm error: %w", err)}
				return
			}

			// Collect the response
			var textContent strings.Builder
			var toolCalls []llm.ToolCall

			for event := range stream {
				switch event.Type {
				case llm.EventTextDelta:
					if decideOn && asyncCh == nil {
						asyncCh = r.Decide.StartAsync(asyncCtx, *r.Grounding)
					}
					textContent.WriteString(event.Text)
					events <- AgentEvent{Type: EventTextDelta, Text: event.Text}

				case llm.EventToolCallStart:
					events <- AgentEvent{Type: EventToolCallStart, ToolCall: event.ToolCall}

				case llm.EventToolCallDone:
					if event.ToolCall != nil {
						toolCalls = append(toolCalls, *event.ToolCall)
					}

				case llm.EventError:
					events <- AgentEvent{Type: EventError, Error: event.Error}
					return
				}
			}

			// Save assistant response to session
			if textContent.Len() > 0 {
				r.Session.Append(session.AssistantMessageEntry(textContent.String()))
			}

			// If no tool calls, we're done
			if len(toolCalls) == 0 {
				// Auto-ingest conversation into Cortex in background
				if r.Cortex != nil && textContent.Len() > 0 {
					cx := r.Cortex
					uMsg := userMsg
					aMsg := textContent.String()
					go cortexadapter.IngestConversation(context.Background(), cx, uMsg, aMsg)
				}
				// DD-2-3: the async decision, if ready within the grace
				// window; otherwise dropped (the client keeps today's rule).
				if asyncCh != nil {
					if res := decide.Await(asyncCh, r.Decide.AsyncGrace()); len(res.Decisions) > 0 {
						events <- AgentEvent{Type: EventDecision, Decisions: res.Decisions}
					}
				}
				events <- AgentEvent{Type: EventDone}
				return
			}

			// Save tool calls to session
			for _, tc := range toolCalls {
				r.Session.Append(session.ToolCallEntry(tc.ID, tc.Name, tc.Input))
			}

			// Execute tools
			for _, tc := range toolCalls {
				// Check for cancellation before each tool
				if ctx.Err() != nil {
					events <- AgentEvent{Type: EventAborted}
					return
				}

				slog.Debug("executing tool", "tool", tc.Name, "id", tc.ID, "input", string(tc.Input))

				result, err := r.Tools.Execute(ctx, tc.Name, tc.Input)
				if err != nil {
					result = tools.ToolResult{Error: err.Error()}
				}

				// Check for cancellation after tool execution
				if ctx.Err() != nil {
					events <- AgentEvent{Type: EventAborted}
					return
				}

				// Log tool result
				if result.Error != "" {
					slog.Warn("tool error", "tool", tc.Name, "id", tc.ID, "error", result.Error)
				} else {
					outPreview := result.Output
					if len(outPreview) > 500 {
						outPreview = outPreview[:500] + "...(truncated)"
					}
					slog.Debug("tool result", "tool", tc.Name, "id", tc.ID, "output_len", len(result.Output), "output", outPreview)
				}

				// Convert tool result images to session image data
				var imgData []session.ImageData
				for _, img := range result.Images {
					imgData = append(imgData, session.ImageData{
						MimeType: img.MimeType,
						Data:     base64.StdEncoding.EncodeToString(img.Data),
					})
				}

				// Save tool result to session
				r.Session.Append(session.ToolResultEntry(tc.ID, result.Output, result.Error, imgData))

				// P7-2/ADR-11: a capability proposal is a fully valid tool
				// result (the tc.ID/tr.ToolCallID pairing above is already
				// satisfied — the agent turn is NOT blocked waiting on
				// confirmation), but the gateway must be able to tell it
				// apart from an ordinary tool_result without string-sniffing
				// the tool name, so it can render a distinct confirm/deny UI.
				eventType := EventToolResult
				if proposal, _ := result.Metadata["capability_proposal"].(bool); proposal {
					eventType = EventCapabilityProposal
				} else if gap, _ := result.Metadata["capability_gap"].(bool); gap {
					eventType = EventCapabilityGap
				}

				events <- AgentEvent{
					Type:     eventType,
					ToolCall: &tc,
					Result:   &result,
				}
			}

			// Loop back for next LLM turn with tool results
		}

		events <- AgentEvent{
			Type:  EventError,
			Error: fmt.Errorf("agent exceeded maximum turns (%d)", maxTurns),
		}
	}()

	return events, nil
}

// RunSync is a convenience method that runs the agent and collects the full text response.
func (r *Runtime) RunSync(ctx context.Context, userMsg string, images []llm.ImageContent) (string, error) {
	events, err := r.Run(ctx, userMsg, images)
	if err != nil {
		return "", err
	}

	var response strings.Builder
	for event := range events {
		switch event.Type {
		case EventTextDelta:
			response.WriteString(event.Text)
		case EventError:
			return response.String(), event.Error
		}
	}

	return response.String(), nil
}

// appendToCurrentUserMessage adds the decide-stage evidence block to the
// user message that started this run (the last user-authored message; tool
// results carry a ToolCallID and are skipped). Mutates msgs in place.
func appendToCurrentUserMessage(msgs []llm.Message, userMsg, block string) {
	fallback := -1
	for i := len(msgs) - 1; i >= 0; i-- {
		if msgs[i].Role != "user" || msgs[i].ToolCallID != "" {
			continue
		}
		if msgs[i].Content == userMsg {
			msgs[i].Content += "\n\n" + block
			return
		}
		if fallback < 0 {
			fallback = i
		}
	}
	if fallback >= 0 {
		msgs[fallback].Content += "\n\n" + block
	}
}
