package config

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
)

func TestDefaultConfig(t *testing.T) {
	cfg := DefaultConfig()
	require.NotNil(t, cfg)

	assert.Equal(t, "127.0.0.1", cfg.Gateway.Host)
	assert.Equal(t, 18789, cfg.Gateway.Port)
	assert.Len(t, cfg.Agents.List, 1)
	assert.Equal(t, "default", cfg.Agents.List[0].ID)
	assert.Equal(t, "anthropic/claude-sonnet-4-5-20250514", cfg.Agents.List[0].Model)
}

func TestLoadMissingFile(t *testing.T) {
	cfg, err := Load("/nonexistent/path/goclaw.json5")
	require.NoError(t, err)
	assert.Equal(t, "default", cfg.Agents.List[0].ID)
}

func TestLoadJSON5(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "goclaw.json5")

	content := `{
  // This is a comment
  "gateway": {
    "host": "0.0.0.0",
    "port": 9999,
  },
  "agents": {
    "list": [
      {
        "id": "test",
        "name": "Test Agent",
        "model": "openai/gpt-4o",
      },
    ],
  },
}`

	err := os.WriteFile(path, []byte(content), 0o644)
	require.NoError(t, err)

	cfg, err := Load(path)
	require.NoError(t, err)

	assert.Equal(t, "0.0.0.0", cfg.Gateway.Host)
	assert.Equal(t, 9999, cfg.Gateway.Port)
	assert.Equal(t, "test", cfg.Agents.List[0].ID)
	assert.Equal(t, "openai/gpt-4o", cfg.Agents.List[0].Model)
}

func TestValidateNoAgents(t *testing.T) {
	cfg := &Config{}
	err := cfg.Validate()
	assert.Error(t, err)
	assert.Contains(t, err.Error(), "at least one agent")
}

func TestValidateNoModel(t *testing.T) {
	cfg := &Config{
		Agents: AgentsConfig{
			List: []AgentConfig{{ID: "x"}},
		},
	}
	err := cfg.Validate()
	assert.Error(t, err)
	assert.Contains(t, err.Error(), "no model")
}

func TestGetAgent(t *testing.T) {
	cfg := DefaultConfig()

	a, ok := cfg.GetAgent("default")
	assert.True(t, ok)
	assert.Equal(t, "Assistant", a.Name)

	_, ok = cfg.GetAgent("nonexistent")
	assert.False(t, ok)
}

func TestStripJSON5(t *testing.T) {
	tests := []struct {
		name  string
		input string
		want  string
	}{
		{
			name:  "strip single-line comment",
			input: "// comment\n{\"key\": \"value\"}",
			want:  "{\"key\": \"value\"}\n",
		},
		{
			name:  "strip trailing comma before }",
			input: `{"key": "value",}`,
			want:  "{\"key\": \"value\"}\n",
		},
		{
			name:  "strip trailing comma before ]",
			input: `["a", "b",]`,
			want:  "[\"a\", \"b\"]\n",
		},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			got := stripJSON5(tt.input)
			assert.Equal(t, tt.want, got)
		})
	}
}

func TestDecideConfigDefaultsAndValidation(t *testing.T) {
	d := &DecideConfig{Enabled: true, SyncQuestions: []DecideQuestion{
		{ID: "intent", Kind: "choice", Text: "q", Options: []DecideOption{{Key: "a", Text: "a"}, {Key: "b", Text: "b"}}}},
		AsyncQuestions: []DecideQuestion{{ID: "suff", Kind: "noul", Text: "s", State: "passages"}}}
	if err := validateDecide(d); err != nil {
		t.Fatal(err)
	}
	if d.BudgetMS != DefaultDecideBudgetMS || d.AsyncGraceMS != DefaultDecideAsyncGraceMS {
		t.Fatalf("defaults not applied: %+v", d)
	}
	if d.SyncQuestions[0].State != "question" {
		t.Fatalf("default state = %q", d.SyncQuestions[0].State)
	}
	bad := []DecideConfig{
		{SyncQuestions: []DecideQuestion{{ID: "x", Kind: "choice", Text: "q"}}},
		{SyncQuestions: []DecideQuestion{{ID: "x", Kind: "rank", Text: "q"}}},
		{SyncQuestions: []DecideQuestion{{ID: "x", Kind: "noul", Text: "q", State: "history"}}},
		{SyncQuestions: []DecideQuestion{{ID: "x", Kind: "noul", Text: "q"}}, AsyncQuestions: []DecideQuestion{{ID: "x", Kind: "noul", Text: "q"}}},
		{SyncQuestions: []DecideQuestion{{Kind: "noul", Text: "q"}}},
	}
	for i := range bad {
		if validateDecide(&bad[i]) == nil {
			t.Fatalf("bad config %d accepted", i)
		}
	}
}

func TestInvalidDecideDisablesStageNotConfig(t *testing.T) {
	c := DefaultConfig()
	c.Agents.List[0].Decide = &DecideConfig{Enabled: true, SyncQuestions: []DecideQuestion{{ID: "x", Kind: "rank", Text: "q"}}}
	if err := c.Validate(); err != nil {
		t.Fatalf("an invalid decide block must not fail config validation: %v", err)
	}
	if c.Agents.List[0].Decide.Enabled {
		t.Fatal("an invalid decide block must disable the stage")
	}
}

func TestLoadJSON5DecideBlock(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "c.json5")
	os.WriteFile(path, []byte(`{
  "agents": {"list": [{
    "id": "default", "model": "llama/local-model",
    "decide": {
      "enabled": true, // learner agent
      "sync_questions": [{"id": "intent", "kind": "choice", "text": "q",
        "options": [{"key": "a", "text": "a"}, {"key": "b", "text": "b"}]}],
      "async_questions": [{"id": "sufficient", "kind": "noul", "text": "s", "state": "passages"}],
      "budget_ms": 1200,
    },
  }]},
}`), 0o644)
	c, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	d := c.Agents.List[0].Decide
	if d == nil || !d.Enabled || d.BudgetMS != 1200 || len(d.AsyncQuestions) != 1 || d.AsyncQuestions[0].State != "passages" {
		t.Fatalf("decide block not loaded: %+v", d)
	}
}

