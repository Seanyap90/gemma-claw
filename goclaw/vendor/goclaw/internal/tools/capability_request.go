package tools

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"time"
)

// CapabilityRequestTool (F-1, CR-SPEC §11, ADR-CR8) lets the model record a
// structured capability gap when a user describes a capability that does not
// exist yet. It NEVER authors, registers, promotes, or executes a manifest —
// its only write is a capability_gaps spec row (I-CR11). The one-shot preview
// (if the user asks for one) is produced by the model's own subsequent chat
// turn using the existing grounded-chat path, not by this tool.
type CapabilityRequestTool struct {
	BaseURL string
	APIKey  string
	Client  *http.Client
}

type capabilityRequestInput struct {
	Description       string `json:"description"`
	DesiredInputScope string `json:"desired_input_scope,omitempty"`
	DesiredOutputType string `json:"desired_output_type,omitempty"`
	Example           string `json:"example,omitempty"`
	// Ship 2 (CAPABILITY-GAP-LOOP-SHIPS.md): optional Gemma-drafted content,
	// stored as data on the gap row for an operator to review and edit --
	// never registered, promoted, or executed by this tool. DraftName must
	// be snake_case (the eventual filename); DraftPrompt/DraftSchema are
	// freeform text the media-worker stores as-is. The manifest's own
	// stage skeleton is filled in server-side from a fixed template, never
	// drafted here -- a manifest supplies data, never code (I-NC31), so the
	// model is never asked to invent stage/op names.
	DraftName   string `json:"draft_name,omitempty"`
	DraftPrompt string `json:"draft_prompt,omitempty"`
	DraftSchema string `json:"draft_schema,omitempty"`
}

func (t *CapabilityRequestTool) Name() string { return "request_capability" }

func (t *CapabilityRequestTool) Description() string {
	return "Record a request for a capability that does not exist yet. Use when the user " +
		"describes something they wish the system could do repeatably (e.g. 'I want you " +
		"to be able to turn a paper's methodology into a checklist'). This captures the " +
		"request as a structured spec for later development — it never creates, runs, or " +
		"promotes a capability.\n\n" +
		"Optionally, when desired_input_scope is 'source', 'passage_set', or 'answer' and " +
		"you are confident what a good capability would look like, also draft draft_name/" +
		"draft_prompt/draft_schema so an operator can review-and-author instead of writing " +
		"them from scratch. Leave all three blank if you are not confident — a missing draft " +
		"is normal and expected for most requests.\n\n" +
		"draft_prompt is a two-part markdown template: system instructions, a line containing " +
		"exactly '---USER---', then the user turn. The user turn references the retrieved " +
		"material with a template variable: use {{windowed.text}} for scope 'source', or " +
		"{{formatted.text}} for scope 'passage_set'/'answer'. For 'passage_set' also use " +
		"{{input.question}}; for 'answer' also use {{input.answer_text}}. Example (a " +
		"'passage_set' capability that checks question coverage):\n" +
		"  draft_prompt: \"You classify how well passages cover a question. For each " +
		"sub-topic the question needs, decide covered/partial/not_covered.\\n---USER---\\n" +
		"Passages:\\n\\n{{formatted.text}}\\n\\nQuestion: {{input.question}}\"\n" +
		"  draft_schema: {\"type\":\"object\",\"additionalProperties\":false," +
		"\"required\":[\"covered\",\"partial\",\"not_covered\"],\"properties\":{" +
		"\"covered\":{\"type\":\"array\",\"items\":{\"type\":\"string\"}}," +
		"\"partial\":{\"type\":\"array\",\"items\":{\"type\":\"string\"}}," +
		"\"not_covered\":{\"type\":\"array\",\"items\":{\"type\":\"string\"}}}}\n" +
		"draft_schema must be a JSON Schema object (as a JSON string) describing exactly the " +
		"fields the prompt asks the model to return — additionalProperties: false, every field " +
		"in required. draft_name must be verb_noun snake_case, matching the existing capability " +
		"naming style (generate_flashcards, claim_verify, coverage_report)."
}

func (t *CapabilityRequestTool) Parameters() json.RawMessage {
	return json.RawMessage(`{
		"type": "object",
		"properties": {
			"description": {
				"type": "string",
				"description": "What the user wants the capability to do, in your own words"
			},
			"desired_input_scope": {
				"type": "string",
				"description": "What input the capability would operate on: source, passage_set, answer, or note_body"
			},
			"desired_output_type": {
				"type": "string",
				"description": "What shape of output the capability would produce: e.g. note_markdown, flashcard_set, annotated_answer, checklist"
			},
			"example": {
				"type": "string",
				"description": "A concrete example of input and expected output, drawn from the user's own words"
			},
			"draft_name": {
				"type": "string",
				"description": "Optional: a snake_case verb_noun name for a drafted capability, e.g. summarize_methodology"
			},
			"draft_prompt": {
				"type": "string",
				"description": "Optional: a drafted prompt for the capability, per the two-part markdown format described above"
			},
			"draft_schema": {
				"type": "string",
				"description": "Optional: a drafted JSON Schema (as a JSON string) for the capability's structured output"
			}
		},
		"required": ["description"]
	}`)
}

func (t *CapabilityRequestTool) client() *http.Client {
	if t.Client != nil {
		return t.Client
	}
	return &http.Client{Timeout: 10 * time.Second}
}

func (t *CapabilityRequestTool) Execute(ctx context.Context, input json.RawMessage) (ToolResult, error) {
	var in capabilityRequestInput
	if err := json.Unmarshal(input, &in); err != nil || in.Description == "" {
		return ToolResult{Error: `request_capability requires a "description"`}, nil
	}

	gapID, err := t.recordStructuredGap(ctx, in)
	if err != nil {
		return ToolResult{
			Output: "I understood the request but couldn't record it right now. " +
				"Tell the user what they described and that it isn't available as a repeatable capability yet.",
			Metadata: map[string]any{"capability_gap": true, "gap_id": ""},
		}, nil
	}

	return ToolResult{
		Output: fmt.Sprintf(
			"Gap recorded (id: %s). This request has been captured as a structured spec "+
				"for a capability that does not exist yet. Tell the user:\n"+
				"1. You understood what they want.\n"+
				"2. This cannot be done repeatably yet — it has been captured so it can become "+
				"a real capability through the development process.\n"+
				"3. If they want to see a one-off preview of what the result might look like, "+
				"they can ask and you will produce one using your existing tools (retrieve.sh). "+
				"Make clear that a preview is a one-time synthesis, not a saved capability.",
			gapID),
		Metadata: map[string]any{
			"capability_gap": true,
			"gap_id":         gapID,
			"description":    in.Description,
		},
	}, nil
}

const gapRequestTimeout = 3 * time.Second

func (t *CapabilityRequestTool) recordStructuredGap(ctx context.Context, in capabilityRequestInput) (string, error) {
	body, err := json.Marshal(map[string]any{
		"name":                in.Description,
		"description":         in.Description,
		"desired_input_scope": in.DesiredInputScope,
		"desired_output_type": in.DesiredOutputType,
		"example":             in.Example,
		"draft_name":          in.DraftName,
		"draft_prompt":        in.DraftPrompt,
		"draft_schema":        in.DraftSchema,
	})
	if err != nil {
		return "", err
	}
	gctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), gapRequestTimeout)
	defer cancel()
	req, err := http.NewRequestWithContext(gctx, http.MethodPost, t.BaseURL+"/capability_gaps", bytes.NewReader(body))
	if err != nil {
		return "", err
	}
	req.Header.Set("Content-Type", "application/json")
	if t.APIKey != "" {
		req.Header.Set("X-API-Key", t.APIKey)
	}
	resp, err := t.client().Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	respBody, _ := io.ReadAll(resp.Body)
	if resp.StatusCode != http.StatusCreated {
		return "", fmt.Errorf("capability_gaps returned %d", resp.StatusCode)
	}
	var result struct {
		ID string `json:"id"`
	}
	if err := json.Unmarshal(respBody, &result); err != nil {
		return "", err
	}
	return result.ID, nil
}

func RegisterCapabilityRequest(reg *Registry, baseURL, apiKey string) {
	reg.Register(&CapabilityRequestTool{BaseURL: baseURL, APIKey: apiKey})
}
