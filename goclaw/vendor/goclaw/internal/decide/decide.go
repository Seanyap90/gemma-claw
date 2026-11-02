// Package decide is goclaw's decide stage (DD-2, DD-SPEC ADR-DD8): before
// the model is called it asks media-worker's POST /v1/systemone typed
// questions about the turn's grounding, and calls context providers for an
// evidence block. It never calls the chat model itself.
//
// Substrate (I-DD6): question ids, option keys and evidence blocks are opaque
// here. Nothing in this package names a topic or a vertical.
//
// Failure is always silent (I-DD2): any error, timeout or bad response yields
// an empty Result, never an error event, so chat proceeds exactly as without
// the stage.
package decide

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/sausheong/goclaw/internal/config"
)

// Passage is one retrieved passage, as the frontend sends it in grounding.
type Passage struct {
	SourceID   string `json:"source_id"`
	ChunkIndex int    `json:"chunk_index"`
	Text       string `json:"text"`
}

// Grounding is the structured grounding a client attaches to chat.send
// (ADR-DD9). ConversationKey is stable across turns (goclaw's own session
// keys are per turn).
type Grounding struct {
	ConversationKey string    `json:"conversationKey"`
	Scope           string    `json:"scope"`
	Question        string    `json:"question"`
	Passages        []Passage `json:"passages"`
	// History is set when earlier turns aren't a prefix of the message text.
	History []HistoryTurn `json:"history,omitempty"`
}

// HistoryTurn is one earlier turn of the conversation.
type HistoryTurn struct {
	Role string `json:"role"`
	Text string `json:"text"`
}

// Decision is one answer from /v1/systemone (media-worker decide.Decision).
type Decision struct {
	ID            string             `json:"id"`
	Kind          string             `json:"kind"`
	Answer        any                `json:"answer"`
	Probabilities map[string]float64 `json:"probabilities"`
	Confidence    *float64           `json:"confidence"`
	Calibrated    bool               `json:"calibrated"`
	Abstained     bool               `json:"abstained"`
	Reason        *string            `json:"reason"`
	Backend       string             `json:"backend"`
	ModelID       string             `json:"model_id"`
	LatencyMS     int                `json:"latency_ms"`
}

// Result is what the stage contributes to a turn. The zero value means
// "contribute nothing".
type Result struct {
	Decisions     []Decision
	EvidenceBlock string
}

// Empty reports whether the result contributes nothing.
func (r Result) Empty() bool { return len(r.Decisions) == 0 && r.EvidenceBlock == "" }

// Client calls media-worker. Same BaseURL/APIKey pattern as
// tools.CapabilityRequestTool.
type Client struct {
	BaseURL string
	APIKey  string
	HTTP    *http.Client
}

func (c *Client) http() *http.Client {
	if c.HTTP != nil {
		return c.HTTP
	}
	return &http.Client{}
}

func (c *Client) postJSON(ctx context.Context, url string, body any, out any) error {
	b, err := json.Marshal(body)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(b))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	if c.APIKey != "" {
		req.Header.Set("X-API-Key", c.APIKey)
	}
	resp, err := c.http().Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		io.Copy(io.Discard, io.LimitReader(resp.Body, 4096))
		return fmt.Errorf("%s: status %d", url, resp.StatusCode)
	}
	return json.NewDecoder(io.LimitReader(resp.Body, 1<<20)).Decode(out)
}

type wireQuestion struct {
	ID      string                `json:"id"`
	Kind    string                `json:"kind"`
	Text    string                `json:"text"`
	Options []config.DecideOption `json:"options,omitempty"`
}

// Ask sends one /v1/systemone request: all questions share one state, so
// media-worker answers them sequentially over one cached prefix.
func (c *Client) Ask(ctx context.Context, state string, qs []config.DecideQuestion) ([]Decision, error) {
	wq := make([]wireQuestion, len(qs))
	for i, q := range qs {
		wq[i] = wireQuestion{ID: q.ID, Kind: q.Kind, Text: q.Text, Options: q.Options}
	}
	var out struct {
		Decisions []Decision `json:"decisions"`
	}
	err := c.postJSON(ctx, strings.TrimRight(c.BaseURL, "/")+"/v1/systemone",
		map[string]any{"state": state, "questions": wq, "caller": "goclaw"}, &out)
	return out.Decisions, err
}

// Provide calls one context provider (DD-3's /diagnosis/interpret shape).
// A provider may also return decisions; like question ids they are opaque here
// and pass straight through to the client.
func (c *Client) Provide(ctx context.Context, url string, g Grounding, userText string) (string, []Decision, error) {
	var out struct {
		EvidenceBlock string     `json:"evidence_block"`
		Decisions     []Decision `json:"decisions"`
	}
	err := c.postJSON(ctx, url, map[string]any{"grounding": g, "user_text": userText}, &out)
	return out.EvidenceBlock, out.Decisions, err
}

// FormatPassages renders passages the way the eval fixtures and the R1
// envelope do: "[source_id: S | chunk: N]\ntext", blank-line separated.
func FormatPassages(ps []Passage) string {
	parts := make([]string, len(ps))
	for i, p := range ps {
		parts[i] = fmt.Sprintf("[source_id: %s | chunk: %d]\n%s", p.SourceID, p.ChunkIndex, p.Text)
	}
	return strings.Join(parts, "\n\n")
}

// StateFor builds a question's state from the grounding. State first,
// question last is media-worker's job; this only picks the material.
func StateFor(kind string, g Grounding) string {
	if kind == "passages" {
		return "Retrieved passages:\n\n" + FormatPassages(g.Passages) + "\n\nLearner question:\n" + g.Question
	}
	return "Learner message:\n" + g.Question
}

// groupByState keeps question order but batches consecutive-or-not questions
// that share a state into one request, so they share a prefix.
func groupByState(qs []config.DecideQuestion) ([]string, map[string][]config.DecideQuestion) {
	var order []string
	groups := map[string][]config.DecideQuestion{}
	for _, q := range qs {
		s := q.State
		if s == "" {
			s = "question"
		}
		if _, ok := groups[s]; !ok {
			order = append(order, s)
		}
		groups[s] = append(groups[s], q)
	}
	return order, groups
}

// Stage runs one agent's configured questions and providers.
type Stage struct {
	Client *Client
	Cfg    config.DecideConfig
}

// NewStage returns nil when the agent has no enabled decide config; a nil
// *Stage is valid and does nothing.
func NewStage(cfg *config.DecideConfig, baseURL, apiKey string) *Stage {
	if cfg == nil || !cfg.Enabled || baseURL == "" {
		return nil
	}
	return &Stage{Client: &Client{BaseURL: baseURL, APIKey: apiKey}, Cfg: *cfg}
}

func (s *Stage) budget() time.Duration {
	ms := s.Cfg.BudgetMS
	if ms <= 0 {
		ms = config.DefaultDecideBudgetMS
	}
	return time.Duration(ms) * time.Millisecond
}

// AsyncGrace is how long the runtime may wait for an async result before
// EventDone.
func (s *Stage) AsyncGrace() time.Duration {
	if s == nil {
		return 0
	}
	ms := s.Cfg.AsyncGraceMS
	if ms <= 0 {
		ms = config.DefaultDecideAsyncGraceMS
	}
	return time.Duration(ms) * time.Millisecond
}

// ask runs every state group sequentially (media-worker serializes decisions
// anyway) and keeps whatever completed before ctx ended: partial results are
// used, failed groups are dropped.
func (s *Stage) ask(ctx context.Context, g Grounding, qs []config.DecideQuestion) []Decision {
	order, groups := groupByState(qs)
	var out []Decision
	for _, st := range order {
		if ctx.Err() != nil {
			break
		}
		ds, err := s.Client.Ask(ctx, StateFor(st, g), groups[st])
		if err != nil {
			slog.Debug("decide: question group dropped", "state", st, "error", err)
			continue
		}
		out = append(out, ds...)
	}
	return out
}

// RunSync runs the sync questions and, in parallel, the context providers,
// within the sync budget. Never returns an error: anything that fails or is
// late contributes nothing.
func (s *Stage) RunSync(ctx context.Context, g Grounding, userText string) Result {
	if s == nil {
		return Result{}
	}
	ctx, cancel := context.WithTimeout(ctx, s.budget())
	defer cancel()

	var (
		mu     sync.Mutex
		res    Result
		blocks = make([]string, len(s.Cfg.ContextProviders))
		wg     sync.WaitGroup
	)
	for i, url := range s.Cfg.ContextProviders {
		wg.Add(1)
		go func(i int, url string) {
			defer wg.Done()
			b, ds, err := s.Client.Provide(ctx, url, g, userText)
			if err != nil {
				slog.Debug("decide: context provider dropped", "url", url, "error", err)
				return
			}
			blocks[i] = strings.TrimSpace(b)
			mu.Lock()
			res.Decisions = append(res.Decisions, ds...)
			mu.Unlock()
		}(i, url)
	}
	if len(s.Cfg.SyncQuestions) > 0 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			ds := s.ask(ctx, g, s.Cfg.SyncQuestions)
			mu.Lock()
			res.Decisions = append(res.Decisions, ds...)
			mu.Unlock()
		}()
	}
	wg.Wait()
	var nonEmpty []string
	for _, b := range blocks {
		if b != "" {
			nonEmpty = append(nonEmpty, b)
		}
	}
	res.EvidenceBlock = strings.Join(nonEmpty, "\n\n")
	return res
}

// StartAsync runs the async questions in the background. The channel yields
// exactly one Result (possibly empty) and is then closed. The caller decides
// how long to wait for it (AsyncGrace); an abandoned result is discarded.
func (s *Stage) StartAsync(ctx context.Context, g Grounding) <-chan Result {
	ch := make(chan Result, 1)
	if s == nil || len(s.Cfg.AsyncQuestions) == 0 {
		ch <- Result{}
		close(ch)
		return ch
	}
	go func() {
		defer close(ch)
		// media-worker's own hard budget is 5 s; allow a little transport slack.
		// Bound to the turn's ctx: an aborted turn has no reader for this.
		actx, cancel := context.WithTimeout(ctx, 6*time.Second)
		defer cancel()
		ch <- Result{Decisions: s.ask(actx, g, s.Cfg.AsyncQuestions)}
	}()
	return ch
}

// Await waits at most grace for an async result; late results are dropped.
func Await(ch <-chan Result, grace time.Duration) Result {
	if ch == nil {
		return Result{}
	}
	t := time.NewTimer(grace)
	defer t.Stop()
	select {
	case r := <-ch:
		return r
	case <-t.C:
		return Result{}
	}
}
