package config

import (
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
)

// Config is the top-level GoClaw configuration.
type Config struct {
	Gateway   GatewayConfig            `json:"gateway"`
	Providers map[string]ProviderConfig `json:"providers"`
	Agents    AgentsConfig             `json:"agents"`
	Bindings  []Binding                `json:"bindings"`
	Channels  ChannelsConfig           `json:"channels"`
	Heartbeat HeartbeatConfig          `json:"heartbeat"`
	Memory    MemoryConfig             `json:"memory"`
	Cortex    CortexConfig             `json:"cortex"`
	Security  SecurityConfig           `json:"security"`

	mu   sync.RWMutex
	path string
}

// ProviderConfig holds connection details for an LLM provider.
type ProviderConfig struct {
	Kind    string `json:"kind"`     // "openai", "anthropic", "openai-compatible"
	BaseURL string `json:"base_url"` // custom API endpoint (e.g. LiteLLM)
	APIKey  string `json:"api_key"`  // API key or auth token
	// ExtraBody is merged into every chat-completions request body sent to an
	// openai-compatible provider (keys the request already sets win). Used to
	// pass llama-server sampler fields go-openai has no struct field for,
	// e.g. {"dry_multiplier": 0, "repeat_penalty": 1.0}.
	ExtraBody map[string]any `json:"extra_body,omitempty"`
}

type GatewayConfig struct {
	Host   string     `json:"host"`
	Port   int        `json:"port"`
	Auth   AuthConfig `json:"auth"`
	Reload ReloadConfig `json:"reload"`
	AllowedOrigins []string `json:"allowedOrigins"`
}

type AuthConfig struct {
	Token string `json:"token"`
}

type ReloadConfig struct {
	Mode string `json:"mode"` // "hybrid", "manual", "auto-restart"
}

type AgentsConfig struct {
	List []AgentConfig `json:"list"`
}

type AgentConfig struct {
	ID           string       `json:"id"`
	Name         string       `json:"name"`
	Workspace    string       `json:"workspace"`
	Model        string       `json:"model"`
	Fallbacks    []string     `json:"fallbacks"`
	Sandbox      string       `json:"sandbox"`                    // "none", "docker", "namespace"
	MaxTurns     int          `json:"maxTurns,omitempty"`         // max tool-use loop iterations (0 = default 25)
	SystemPrompt string       `json:"system_prompt,omitempty"`    // inline system prompt (overrides IDENTITY.md)
	Tools        ToolPolicy   `json:"tools"`
	Cron         []CronConfig `json:"cron,omitempty"`
	// Decide (DD-2-2, DD-SPEC ADR-DD8): the per-agent decide stage. Nil or
	// Enabled=false means the stage is a no-op and the assembled prompt is
	// byte-identical to an agent without it (I-DD5).
	Decide *DecideConfig `json:"decide,omitempty"`
}

// DecideConfig configures the goclaw decide stage for one agent. Questions
// are data: goclaw sends them to media-worker's /v1/systemone and only ever
// sees question ids, probabilities, and opaque evidence blocks (I-DD6).
type DecideConfig struct {
	Enabled bool `json:"enabled"`
	// SyncQuestions run before the first model call, in order, on the
	// learner's question (a short state -- the measured cheap case).
	SyncQuestions []DecideQuestion `json:"sync_questions,omitempty"`
	// AsyncQuestions run alongside generation; their decision event is
	// emitted before EventDone if ready within AsyncGraceMS, else dropped.
	AsyncQuestions []DecideQuestion `json:"async_questions,omitempty"`
	// ContextProviders are URLs (POST {grounding, user_text} ->
	// {evidence_block}) called in parallel with the sync questions.
	ContextProviders []string `json:"context_providers,omitempty"`
	BudgetMS         int      `json:"budget_ms,omitempty"`      // sync budget; default 1500
	AsyncGraceMS     int      `json:"async_grace_ms,omitempty"` // default 500
}

// DecideQuestion is one /v1/systemone question plus which part of the
// grounding becomes its state.
type DecideQuestion struct {
	ID      string         `json:"id"`
	Kind    string         `json:"kind"` // "choice" | "noul" | "score"
	Text    string         `json:"text"`
	Options []DecideOption `json:"options,omitempty"`
	// State: "question" (the learner's message) or "passages" (retrieved
	// passages followed by the question). Default "question".
	State string `json:"state,omitempty"`
}

type DecideOption struct {
	Key  string `json:"key"`
	Text string `json:"text"`
}

const (
	DefaultDecideBudgetMS     = 1500
	DefaultDecideAsyncGraceMS = 500
	maxDecideOptions          = 20
)

// validateDecide fills defaults and checks the questions. It returns an
// error describing the first problem; the caller disables the stage rather
// than failing config load, because decide is optional (I-DD2: it must never
// take chat down).
func validateDecide(d *DecideConfig) error {
	if d.BudgetMS <= 0 {
		d.BudgetMS = DefaultDecideBudgetMS
	}
	if d.AsyncGraceMS <= 0 {
		d.AsyncGraceMS = DefaultDecideAsyncGraceMS
	}
	seen := map[string]bool{}
	for _, qs := range [][]DecideQuestion{d.SyncQuestions, d.AsyncQuestions} {
		for i := range qs {
			q := &qs[i]
			if q.ID == "" || q.Text == "" {
				return fmt.Errorf("decide question %d: id and text are required", i)
			}
			if seen[q.ID] {
				return fmt.Errorf("decide question %q: duplicate id", q.ID)
			}
			seen[q.ID] = true
			if q.State == "" {
				q.State = "question"
			}
			if q.State != "question" && q.State != "passages" {
				return fmt.Errorf("decide question %q: state must be question or passages", q.ID)
			}
			switch q.Kind {
			case "noul":
			case "choice", "score":
				if len(q.Options) < 2 || len(q.Options) > maxDecideOptions {
					return fmt.Errorf("decide question %q: needs 2..%d options", q.ID, maxDecideOptions)
				}
			default:
				return fmt.Errorf("decide question %q: unknown kind %q", q.ID, q.Kind)
			}
		}
	}
	return nil
}

type CronConfig struct {
	Name     string `json:"name"`
	Schedule string `json:"schedule"` // duration string: "30m", "1h", "24h"
	Prompt   string `json:"prompt"`
}

type ToolPolicy struct {
	Allow []string `json:"allow"`
	Deny  []string `json:"deny"`
}

type Binding struct {
	AgentID string       `json:"agentId"`
	Match   BindingMatch `json:"match"`
}

type BindingMatch struct {
	Channel   string     `json:"channel,omitempty"`
	AccountID string     `json:"accountId,omitempty"`
	ChatType  string     `json:"chatType,omitempty"`
	Peer      *PeerMatch `json:"peer,omitempty"`
}

type PeerMatch struct {
	ID   string `json:"id,omitempty"`
	Kind string `json:"kind,omitempty"`
}

type ChannelsConfig struct {
	Telegram TelegramConfig `json:"telegram"`
	WhatsApp WhatsAppConfig `json:"whatsapp"`
	CLI      CLIConfig      `json:"cli"`
}

type WhatsAppConfig struct {
	PhoneNumber    string   `json:"phone_number"`    // for display/identification only
	DBPath         string   `json:"db_path"`          // SQLite path for device state (default: ~/.goclaw/whatsapp.db)
	AllowedSenders []string `json:"allowed_senders"`  // phone numbers or JIDs allowed to send messages (empty = allow all)
}

type TelegramConfig struct {
	Token string `json:"token"`
	Mode  string `json:"mode"` // "polling" or "webhook"
}

type CLIConfig struct {
	Enabled     bool `json:"enabled"`
	Interactive bool `json:"interactive"`
}

type HeartbeatConfig struct {
	Interval string `json:"interval"`
	Enabled  bool   `json:"enabled"`
}

type MemoryConfig struct {
	Enabled           bool   `json:"enabled"`
	EmbeddingProvider string `json:"embeddingProvider"`
	EmbeddingModel    string `json:"embeddingModel"`
	MaxEntries        int    `json:"maxEntries"`
}

type CortexConfig struct {
	Enabled  bool   `json:"enabled"`
	DBPath   string `json:"dbPath"`   // path to brain.db (default: ~/.goclaw/brain.db)
	LLMModel string `json:"llmModel"` // model for extraction/decomposition (default: gpt-4o-mini)
}

type SecurityConfig struct {
	ExecApprovals ExecApprovalsConfig `json:"execApprovals"`
	DMPolicy      DMPolicyConfig      `json:"dmPolicy"`
	GroupPolicy   GroupPolicyConfig    `json:"groupPolicy"`
}

type ExecApprovalsConfig struct {
	Level     string   `json:"level"` // "deny", "allowlist", "full"
	Allowlist []string `json:"allowlist"`
}

type DMPolicyConfig struct {
	UnknownSenders string `json:"unknownSenders"` // "ignore", "respond", "notify"
}

type GroupPolicyConfig struct {
	RequireMention bool `json:"requireMention"`
}

// DefaultDataDir returns the default GoClaw data directory.
func DefaultDataDir() string {
	home, err := os.UserHomeDir()
	if err != nil {
		return ".goclaw"
	}
	return filepath.Join(home, ".goclaw")
}

// DefaultConfigPath returns the default config file path.
func DefaultConfigPath() string {
	return filepath.Join(DefaultDataDir(), "goclaw.json5")
}

// Load reads and parses a GoClaw config file. It supports JSON5 by
// stripping comments and trailing commas before unmarshalling.
func Load(path string) (*Config, error) {
	if path == "" {
		path = DefaultConfigPath()
	}

	data, err := os.ReadFile(path)
	if err != nil {
		if os.IsNotExist(err) {
			cfg := DefaultConfig()
			cfg.path = path
			return cfg, nil
		}
		return nil, fmt.Errorf("read config: %w", err)
	}

	// Warn if config file is readable by group or others (may expose API keys).
	// Skip on Windows where Unix file permissions are not meaningful.
	if runtime.GOOS != "windows" {
		if info, statErr := os.Stat(path); statErr == nil {
			mode := info.Mode().Perm()
			if mode&0o077 != 0 {
				slog.Warn("config file has overly permissive permissions",
					"path", path,
					"mode", fmt.Sprintf("%04o", mode),
					"recommended", "0600",
					"fix", fmt.Sprintf("chmod 600 %s", path),
				)
			}
		}
	}

	// Strip JSON5 features (single-line comments, trailing commas) for stdlib JSON parsing.
	cleaned := stripJSON5(string(data))

	var cfg Config
	if err := json.Unmarshal([]byte(cleaned), &cfg); err != nil {
		return nil, fmt.Errorf("parse config: %w", err)
	}
	cfg.path = path

	if err := cfg.Validate(); err != nil {
		return nil, fmt.Errorf("validate config: %w", err)
	}

	return &cfg, nil
}

// DefaultConfig returns a Config with sensible defaults.
func DefaultConfig() *Config {
	return &Config{
		Gateway: GatewayConfig{
			Host: "127.0.0.1",
			Port: 18789,
			Reload: ReloadConfig{Mode: "hybrid"},
		},
		Providers: map[string]ProviderConfig{},
		Agents: AgentsConfig{
			List: []AgentConfig{
				{
					ID:        "default",
					Name:      "Assistant",
					Workspace: filepath.Join(DefaultDataDir(), "workspace-default"),
					Model:     "anthropic/claude-sonnet-4-5-20250514",
					Sandbox:   "none",
					Tools: ToolPolicy{
						Allow: []string{"read_file", "write_file", "edit_file", "bash", "web_fetch", "web_search", "browser", "send_message", "cron"},
					},
				},
			},
		},
		Bindings: []Binding{
			{AgentID: "default", Match: BindingMatch{Channel: "cli"}},
		},
		Channels: ChannelsConfig{
			CLI: CLIConfig{Enabled: true, Interactive: true},
		},
		Heartbeat: HeartbeatConfig{
			Interval: "30m",
			Enabled:  false,
		},
		Security: SecurityConfig{
			ExecApprovals: ExecApprovalsConfig{
				Level:     "full",
				Allowlist: []string{"ls", "cat", "find", "grep", "head", "tail", "wc", "pwd", "date"},
			},
			DMPolicy:    DMPolicyConfig{UnknownSenders: "ignore"},
			GroupPolicy: GroupPolicyConfig{RequireMention: true},
		},
	}
}

// GetProvider returns the provider config for the given name, falling back to
// env vars if not explicitly configured.
func (c *Config) GetProvider(name string) ProviderConfig {
	c.mu.RLock()
	defer c.mu.RUnlock()
	if p, ok := c.Providers[name]; ok {
		return p
	}
	return ProviderConfig{}
}

// Validate checks the config for required fields and applies defaults.
func (c *Config) Validate() error {
	if c.Gateway.Port == 0 {
		c.Gateway.Port = 18789
	}
	if c.Gateway.Host == "" {
		c.Gateway.Host = "127.0.0.1"
	}
	if c.Gateway.Reload.Mode == "" {
		c.Gateway.Reload.Mode = "hybrid"
	}

	if len(c.Agents.List) == 0 {
		return errors.New("at least one agent must be configured")
	}

	for i := range c.Agents.List {
		a := &c.Agents.List[i]
		if a.ID == "" {
			return fmt.Errorf("agent at index %d has no id", i)
		}
		if a.Model == "" {
			return fmt.Errorf("agent %q has no model", a.ID)
		}
		if a.Workspace == "" {
			a.Workspace = filepath.Join(DefaultDataDir(), "workspace-"+a.ID)
		}
		if a.Sandbox == "" {
			a.Sandbox = "none"
		}
		if a.Decide != nil {
			if err := validateDecide(a.Decide); err != nil {
				slog.Warn("decide stage disabled: invalid config", "agent", a.ID, "error", err)
				a.Decide.Enabled = false
			}
		}
	}

	return nil
}

// GetAgent returns the agent config for the given ID.
func (c *Config) GetAgent(id string) (*AgentConfig, bool) {
	c.mu.RLock()
	defer c.mu.RUnlock()
	for i := range c.Agents.List {
		if c.Agents.List[i].ID == id {
			return &c.Agents.List[i], true
		}
	}
	return nil, false
}

// Path returns the file path this config was loaded from.
func (c *Config) Path() string {
	return c.path
}

// SetPath sets the file path for saving.
func (c *Config) SetPath(path string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.path = path
}

// Save writes the config to disk as formatted JSON.
func (c *Config) Save() error {
	c.mu.RLock()
	path := c.path
	c.mu.RUnlock()

	if path == "" {
		path = DefaultConfigPath()
	}

	data, err := json.MarshalIndent(c, "", "  ")
	if err != nil {
		return fmt.Errorf("marshal config: %w", err)
	}

	if err := os.WriteFile(path, data, 0o600); err != nil {
		return fmt.Errorf("write config: %w", err)
	}

	return nil
}

// stripJSON5 removes single-line comments and trailing commas from JSON5
// to produce valid JSON for the stdlib parser.
func stripJSON5(s string) string {
	var b strings.Builder
	lines := strings.Split(s, "\n")
	for _, line := range lines {
		trimmed := strings.TrimSpace(line)
		// Skip full-line comments
		if strings.HasPrefix(trimmed, "//") {
			continue
		}
		// Remove inline comments (naive: doesn't handle // inside strings,
		// but sufficient for typical config files)
		if idx := strings.Index(line, "//"); idx >= 0 {
			// Only strip if not inside a quoted string
			if !inString(line, idx) {
				line = line[:idx]
			}
		}
		b.WriteString(line)
		b.WriteByte('\n')
	}

	// Remove trailing commas before } or ]
	result := b.String()
	result = removeTrailingCommas(result)
	return result
}

// inString checks if position pos in line is inside a JSON string literal.
func inString(line string, pos int) bool {
	inStr := false
	for i := 0; i < pos; i++ {
		if line[i] == '"' && (i == 0 || line[i-1] != '\\') {
			inStr = !inStr
		}
	}
	return inStr
}

// removeTrailingCommas removes commas that appear before } or ] (with optional whitespace).
func removeTrailingCommas(s string) string {
	runes := []rune(s)
	var out []rune
	for i := 0; i < len(runes); i++ {
		if runes[i] == ',' {
			// Look ahead past whitespace for } or ]
			j := i + 1
			for j < len(runes) && (runes[j] == ' ' || runes[j] == '\t' || runes[j] == '\n' || runes[j] == '\r') {
				j++
			}
			if j < len(runes) && (runes[j] == '}' || runes[j] == ']') {
				continue // skip this trailing comma
			}
		}
		out = append(out, runes[i])
	}
	return string(out)
}
