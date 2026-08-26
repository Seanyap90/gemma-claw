package tools

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"time"
)

// CapabilityProposalTool lets the model propose invoking a registered
// media-worker capability (NITRO-CKO §6.9, P5-2/P5-4) without ever executing
// it itself. ADR-11: model-resolved intent always terminates in confirmation.
// Execute NEVER calls the capability's run route — it only validates the
// name against the live registry and records a proposal for a human to
// confirm out-of-band via the chat.confirm RPC (internal/gateway/websocket.go).
// The actual HTTP execution lives entirely in that RPC handler, not here, so
// there is no code path by which this tool's own Execute can cause a
// capability to run.
type CapabilityProposalTool struct {
	// BaseURL is media-worker's base URL, e.g. http://media-worker:9000.
	BaseURL string
	APIKey  string
	Client  *http.Client
}

type capabilityProposalInput struct {
	Name      string          `json:"name"`
	Arguments json.RawMessage `json:"arguments,omitempty"`
}

type capabilityListingEntry struct {
	Name     string `json:"name"`
	Status   string `json:"status"`
	Runnable bool   `json:"runnable"`
}

type capabilityListing struct {
	Capabilities []capabilityListingEntry `json:"capabilities"`
}

func (t *CapabilityProposalTool) Name() string { return "propose_capability" }

// Description is deliberately short and names no other tool: an earlier
// version spelled out "never a substitute for retrieve.sh/digest.sh/
// reinspect.sh/correction.sh", which measurably increased those tools'
// salience at the wrong moment instead of decreasing propose_capability's —
// a live A/B (eval/routing/, reinspect cases, 2026-08-13) showed reinspect
// routing drop from its established ~2/3 baseline to ~1/3 with that longer
// description present, and recover to ~2/3 with it removed. Rely on
// IDENTITY.md's own existing rules to stay authoritative for the other 5
// branches instead of re-litigating them here.
func (t *CapabilityProposalTool) Description() string {
	return "Propose invoking a registered capability by its exact name. This never executes " +
		"anything by itself — it only records a proposal that a human must separately confirm " +
		"before it runs. Use only when the request explicitly names or unambiguously matches one " +
		"specific registered capability."
}

func (t *CapabilityProposalTool) Parameters() json.RawMessage {
	return json.RawMessage(`{
		"type": "object",
		"properties": {
			"name": {"type": "string", "description": "Exact capability name from the registry"},
			"arguments": {"type": "object", "description": "Arguments for the capability run route, e.g. {\"source_id\": \"...\"}"}
		},
		"required": ["name"]
	}`)
}

func (t *CapabilityProposalTool) client() *http.Client {
	if t.Client != nil {
		return t.Client
	}
	return &http.Client{Timeout: 10 * time.Second}
}

// Execute validates the proposed capability exists and is runnable (a
// proposed/non-promoted manifest is rejected here, same as media-worker's
// own 409 gate would reject at run time — but rejected before ever reaching
// the user as a confirmable proposal, since confirming something that can
// only fail is a wasted round trip), then returns a ToolResult carrying the
// proposal in Metadata.
func (t *CapabilityProposalTool) Execute(ctx context.Context, input json.RawMessage) (ToolResult, error) {
	var in capabilityProposalInput
	if err := json.Unmarshal(input, &in); err != nil || in.Name == "" {
		return ToolResult{Error: `propose_capability requires a "name"`}, nil
	}

	found, err := t.lookupCapability(ctx, in.Name)
	if err != nil {
		return ToolResult{Error: err.Error()}, nil
	}
	if found == nil {
		// P9-1 (ADR-10; SPEC 2.2's dataflow diagram: "gap recorded; STOP").
		// Best-effort: a media-worker outage must not change what the model
		// sees here (still the same "no capability" error, either way) --
		// this call's only side effect is a row for a human, or P10's
		// offline step, to read later. Never blocks, never retried, never
		// escalated into a different error message on failure.
		t.recordGap(ctx, in.Name, in.Arguments)
		// F-1: redirect within the turn. If the model reached for
		// propose_capability with a name that does not exist, the user is
		// almost always describing a NEW capability -- steer it to
		// request_capability (Explicit-B) rather than leaving a dead end.
		return ToolResult{Error: fmt.Sprintf(
			"no capability named %q is registered. Do not invent capability names. "+
				"If the user is describing a new capability that does not exist yet, "+
				"use request_capability instead to record their request.", in.Name)}, nil
	}
	if !found.Runnable {
		return ToolResult{Error: fmt.Sprintf(
			"capability %q exists but is %q, not runnable yet (needs promotion)", in.Name, found.Status)}, nil
	}

	proposalID := generateProposalID()
	argsJSON := json.RawMessage(in.Arguments)
	if len(argsJSON) == 0 {
		argsJSON = json.RawMessage(`{}`)
	}

	return ToolResult{
		Output: fmt.Sprintf(
			"Proposal recorded (id: %s) for capability %q with arguments %s. "+
				"This has NOT run yet — it will only execute if the user explicitly confirms it.",
			proposalID, in.Name, string(argsJSON)),
		Metadata: map[string]any{
			"capability_proposal": true,
			"proposal_id":         proposalID,
			"capability_name":     in.Name,
			"arguments":           argsJSON,
		},
	}, nil
}

func (t *CapabilityProposalTool) lookupCapability(ctx context.Context, name string) (*capabilityListingEntry, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, t.BaseURL+"/capabilities", nil)
	if err != nil {
		return nil, fmt.Errorf("capability registry unreachable: %w", err)
	}
	if t.APIKey != "" {
		req.Header.Set("X-API-Key", t.APIKey)
	}
	resp, err := t.client().Do(req)
	if err != nil {
		return nil, fmt.Errorf("capability registry unreachable: %w", err)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("capability registry returned %d", resp.StatusCode)
	}

	var listing capabilityListing
	if err := json.Unmarshal(body, &listing); err != nil {
		return nil, fmt.Errorf("capability registry returned an unreadable listing")
	}
	for i := range listing.Capabilities {
		if listing.Capabilities[i].Name == name {
			return &listing.Capabilities[i], nil
		}
	}
	return nil, nil
}

// recordGap posts to media-worker's POST /capability_gaps (P9-1).
// Deliberately fire-and-forget from the caller's perspective: errors are
// swallowed here, never surfaced to the model or the user, and bounded to
// a short timeout of its own (independent of t.client()'s configured
// timeout) so a media-worker outage adds at most gapRecordTimeout to an
// error response that was already going to say "no capability", not up to
// t.client()'s full budget on top of it.
const gapRecordTimeout = 3 * time.Second

func (t *CapabilityProposalTool) recordGap(ctx context.Context, name string, arguments json.RawMessage) {
	body, err := json.Marshal(map[string]any{"name": name, "arguments": arguments})
	if err != nil {
		return
	}
	gctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), gapRecordTimeout)
	defer cancel()
	req, err := http.NewRequestWithContext(gctx, http.MethodPost, t.BaseURL+"/capability_gaps", bytes.NewReader(body))
	if err != nil {
		return
	}
	req.Header.Set("Content-Type", "application/json")
	if t.APIKey != "" {
		req.Header.Set("X-API-Key", t.APIKey)
	}
	resp, err := t.client().Do(req)
	if err != nil {
		return
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)
}

func generateProposalID() string {
	b := make([]byte, 8)
	if _, err := rand.Read(b); err != nil {
		return fmt.Sprintf("prop_%d", time.Now().UnixNano())
	}
	return "prop_" + hex.EncodeToString(b)
}

// RegisterCapabilityProposal registers the propose_capability tool. baseURL/
// apiKey are the same media-worker coordinates the shell tools already use
// (MEDIA_URL / MEDIA_WORKER_API_KEY in this deployment's env — see
// docker-compose.yml's goclaw service).
func RegisterCapabilityProposal(reg *Registry, baseURL, apiKey string) {
	reg.Register(&CapabilityProposalTool{BaseURL: baseURL, APIKey: apiKey})
}
