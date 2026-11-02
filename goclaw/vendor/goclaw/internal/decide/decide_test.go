package decide

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/sausheong/goclaw/internal/config"
)

var intentQ = config.DecideQuestion{ID: "intent", Kind: "choice", Text: "What is the learner doing?",
	Options: []config.DecideOption{{Key: "concept", Text: "asking"}, {Key: "diagnose", Text: "failure"}}}
var suffQ = config.DecideQuestion{ID: "sufficient", Kind: "noul", Text: "The passages answer it.", State: "passages"}

var g = Grounding{ConversationKey: "c1", Scope: "note", Question: "why does it fail?",
	Passages: []Passage{{SourceID: "s1", ChunkIndex: 3, Text: "passage text"}}}

type sysoneReq struct {
	State     string         `json:"state"`
	Questions []wireQuestion `json:"questions"`
	Caller    string         `json:"caller"`
}

// stub answers every question with answer=<id>-ok; behaviour per path is
// overridable.
func stub(t *testing.T, h func(w http.ResponseWriter, r *http.Request, body sysoneReq)) (*httptest.Server, *[]sysoneReq) {
	t.Helper()
	var seen []sysoneReq
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-API-Key") != "k" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		var body sysoneReq
		if r.URL.Path == "/v1/systemone" {
			json.NewDecoder(r.Body).Decode(&body)
			seen = append(seen, body)
		}
		if h != nil {
			h(w, r, body)
			return
		}
		writeDecisions(w, body)
	}))
	t.Cleanup(srv.Close)
	return srv, &seen
}

func writeDecisions(w http.ResponseWriter, body sysoneReq) {
	ds := make([]map[string]any, len(body.Questions))
	for i, q := range body.Questions {
		ds[i] = map[string]any{"id": q.ID, "kind": q.Kind, "answer": q.ID + "-ok", "calibrated": false,
			"abstained": false, "backend": "logprob_readout", "model_id": "m", "latency_ms": 5,
			"probabilities": map[string]float64{"x": 1}}
	}
	json.NewEncoder(w).Encode(map[string]any{"decisions": ds})
}

func stage(url string, cfg config.DecideConfig) *Stage {
	cfg.Enabled = true
	return NewStage(&cfg, url, "k")
}

func TestNewStageNilWhenDisabled(t *testing.T) {
	if NewStage(nil, "http://x", "k") != nil {
		t.Fatal("nil config must give a nil stage")
	}
	if NewStage(&config.DecideConfig{Enabled: false}, "http://x", "k") != nil {
		t.Fatal("disabled config must give a nil stage")
	}
	if NewStage(&config.DecideConfig{Enabled: true}, "", "k") != nil {
		t.Fatal("no media-worker URL must give a nil stage")
	}
	var s *Stage
	if !s.RunSync(context.Background(), g, "x").Empty() {
		t.Fatal("nil stage must contribute nothing")
	}
	if !Await(s.StartAsync(context.Background(), g), time.Second).Empty() {
		t.Fatal("nil stage async must contribute nothing")
	}
}

func TestSyncGroupsByStateAndBuildsStates(t *testing.T) {
	srv, seen := stub(t, nil)
	q2 := config.DecideQuestion{ID: "obs", Kind: "noul", Text: "has output"}
	r := stage(srv.URL, config.DecideConfig{SyncQuestions: []config.DecideQuestion{intentQ, suffQ, q2}}).
		RunSync(context.Background(), g, "x")
	if len(r.Decisions) != 3 {
		t.Fatalf("want 3 decisions, got %d", len(r.Decisions))
	}
	if len(*seen) != 2 {
		t.Fatalf("questions sharing a state must share a request; got %d requests", len(*seen))
	}
	first, second := (*seen)[0], (*seen)[1]
	if first.State != "Learner message:\nwhy does it fail?" || len(first.Questions) != 2 {
		t.Fatalf("question-state request wrong: %+v", first)
	}
	if !strings.HasPrefix(second.State, "Retrieved passages:\n\n[source_id: s1 | chunk: 3]\npassage text") ||
		!strings.HasSuffix(second.State, "Learner question:\nwhy does it fail?") {
		t.Fatalf("passages state wrong: %q", second.State)
	}
	if first.Caller != "goclaw" {
		t.Fatalf("caller = %q", first.Caller)
	}
}

func TestSync5xxContributesNothing(t *testing.T) {
	srv, _ := stub(t, func(w http.ResponseWriter, r *http.Request, _ sysoneReq) {
		w.WriteHeader(http.StatusInternalServerError)
	})
	r := stage(srv.URL, config.DecideConfig{SyncQuestions: []config.DecideQuestion{intentQ}}).
		RunSync(context.Background(), g, "x")
	if !r.Empty() {
		t.Fatalf("5xx must give an empty result, got %+v", r)
	}
}

func TestSyncTimeoutHonoursBudget(t *testing.T) {
	srv, _ := stub(t, func(w http.ResponseWriter, r *http.Request, body sysoneReq) {
		select {
		case <-time.After(2 * time.Second):
		case <-r.Context().Done():
		}
		writeDecisions(w, body)
	})
	t0 := time.Now()
	r := stage(srv.URL, config.DecideConfig{BudgetMS: 100, SyncQuestions: []config.DecideQuestion{intentQ}}).
		RunSync(context.Background(), g, "x")
	if el := time.Since(t0); el > 500*time.Millisecond {
		t.Fatalf("budget 100ms took %v", el)
	}
	if !r.Empty() {
		t.Fatal("timed-out result must be empty")
	}
}

func TestPartialResultsKept(t *testing.T) {
	srv, _ := stub(t, func(w http.ResponseWriter, r *http.Request, body sysoneReq) {
		if strings.HasPrefix(body.State, "Retrieved passages") {
			w.WriteHeader(http.StatusBadGateway)
			return
		}
		writeDecisions(w, body)
	})
	r := stage(srv.URL, config.DecideConfig{SyncQuestions: []config.DecideQuestion{intentQ, suffQ}}).
		RunSync(context.Background(), g, "x")
	if len(r.Decisions) != 1 || r.Decisions[0].ID != "intent" {
		t.Fatalf("want only the intent decision, got %+v", r.Decisions)
	}
}

func TestProvidersRunInParallelAndJoin(t *testing.T) {
	var calls int32
	srv, _ := stub(t, func(w http.ResponseWriter, r *http.Request, body sysoneReq) {
		switch r.URL.Path {
		case "/p1", "/p2":
			atomic.AddInt32(&calls, 1)
			time.Sleep(150 * time.Millisecond)
			var in map[string]any
			json.NewDecoder(r.Body).Decode(&in)
			if in["user_text"] != "the turn" || in["grounding"] == nil {
				w.WriteHeader(http.StatusBadRequest)
				return
			}
			json.NewEncoder(w).Encode(map[string]string{"evidence_block": "  block " + r.URL.Path + " \n"})
		case "/empty":
			json.NewEncoder(w).Encode(map[string]string{"evidence_block": ""})
		case "/down":
			w.WriteHeader(http.StatusServiceUnavailable)
		default:
			writeDecisions(w, body)
		}
	})
	s := stage(srv.URL, config.DecideConfig{BudgetMS: 1000,
		ContextProviders: []string{srv.URL + "/p1", srv.URL + "/down", srv.URL + "/empty", srv.URL + "/p2"},
		SyncQuestions:    []config.DecideQuestion{intentQ}})
	t0 := time.Now()
	r := s.RunSync(context.Background(), g, "the turn")
	if el := time.Since(t0); el > 280*time.Millisecond {
		t.Fatalf("providers should run in parallel; took %v", el)
	}
	if r.EvidenceBlock != "block /p1\n\nblock /p2" {
		t.Fatalf("evidence = %q", r.EvidenceBlock)
	}
	if len(r.Decisions) != 1 {
		t.Fatal("decisions must still arrive alongside providers")
	}
}

func TestAsyncDeliversOnceAndGraceDropsLate(t *testing.T) {
	srv, _ := stub(t, nil)
	s := stage(srv.URL, config.DecideConfig{AsyncGraceMS: 200, AsyncQuestions: []config.DecideQuestion{suffQ}})
	r := Await(s.StartAsync(context.Background(), g), s.AsyncGrace())
	if len(r.Decisions) != 1 || r.Decisions[0].ID != "sufficient" {
		t.Fatalf("async result %+v", r)
	}

	slow, _ := stub(t, func(w http.ResponseWriter, r *http.Request, body sysoneReq) {
		time.Sleep(600 * time.Millisecond)
		writeDecisions(w, body)
	})
	s2 := stage(slow.URL, config.DecideConfig{AsyncGraceMS: 100, AsyncQuestions: []config.DecideQuestion{suffQ}})
	t0 := time.Now()
	r2 := Await(s2.StartAsync(context.Background(), g), s2.AsyncGrace())
	if el := time.Since(t0); el > 300*time.Millisecond {
		t.Fatalf("Await must not exceed grace; took %v", el)
	}
	if !r2.Empty() {
		t.Fatal("a late async result must be dropped")
	}
}

func TestAsyncStopsWhenTurnIsCancelled(t *testing.T) {
	srv, _ := stub(t, func(w http.ResponseWriter, r *http.Request, body sysoneReq) {
		select {
		case <-time.After(2 * time.Second):
		case <-r.Context().Done():
			return
		}
		writeDecisions(w, body)
	})
	s := stage(srv.URL, config.DecideConfig{AsyncQuestions: []config.DecideQuestion{suffQ}})
	ctx, cancel := context.WithCancel(context.Background())
	ch := s.StartAsync(ctx, g)
	cancel()
	t0 := time.Now()
	if r := Await(ch, 3*time.Second); !r.Empty() {
		t.Fatalf("cancelled turn must give an empty result, got %+v", r)
	}
	if el := time.Since(t0); el > 500*time.Millisecond {
		t.Fatalf("cancel should end the decision promptly; took %v", el)
	}
}

func TestProviderDecisionsPassThroughWithSyncQuestions(t *testing.T) {
	srv, _ := stub(t, func(w http.ResponseWriter, r *http.Request, body sysoneReq) {
		if r.URL.Path == "/p" {
			json.NewEncoder(w).Encode(map[string]any{"evidence_block": "b",
				"decisions": []map[string]any{{"id": "computed_fix", "kind": "noul", "answer": true}}})
			return
		}
		writeDecisions(w, body)
	})
	s := stage(srv.URL, config.DecideConfig{BudgetMS: 1000,
		ContextProviders: []string{srv.URL + "/p"},
		SyncQuestions:    []config.DecideQuestion{intentQ}})
	r := s.RunSync(context.Background(), g, "the turn")
	ids := map[string]bool{}
	for _, d := range r.Decisions {
		ids[d.ID] = true
	}
	if !ids["computed_fix"] || !ids[intentQ.ID] || len(r.Decisions) != 2 {
		t.Fatalf("want both the provider's and the question's decisions, got %+v", r.Decisions)
	}
}
