/* Local implementation of the Engine interface, backed by llama-server's
   OpenAI-compatible surface (ADR-12, NITRO-CKO-SPEC.md). This is the SAME
   resident model media-worker's own enrichment client talks to
   (MW/server.py's generate_enrichment) -- request shape (model name,
   chat_template_kwargs, response_format json_schema) mirrors that exactly,
   not reinvented. Previously this spoke Ollama's API; ADR-12 retargets it
   because Ollama was never actually resident on this stack's GPU budget
   (gemma is) and the frontend had no local engine that worked without a
   separate install. No API key: llama-server's debug port (docker-compose.yml,
   published for curl debugging) has neither auth nor a CORS restriction.

   Default base URL is the same-origin /llm proxy (vite.config.ts), not
   llama-server's port directly -- "localhost:8080" resolves against the
   BROWSER's host, so it silently broke chat/flashcards from any device other
   than the one llama-server runs on (found live, "cannot connect to
   localhost" from a second device over Tailscale). Mirrors cko/config.ts's
   DEFAULT_CKO_BASE_URL fix for the identical problem. Settings' "Local model
   server" field still overrides this for a llama-server on a different host. */

import type {
  ChatMessage,
  CompletionOptions,
  Engine,
  EngineCapabilities,
  StructuredOptions,
  TokenHandler,
  TranscriptResult,
  TtsOptions,
} from "./types";
import { EngineError } from "./types";

const DEFAULT_BASE_URL = "/llm";
const MODEL_NAME = "local-model"; // matches LLAMA_MODEL_NAME (docker-compose.yml); one resident model, no fast/strong split (ADR-12)

export class LocalEngine implements Engine {
  readonly mode = "local" as const;

  private readonly baseUrl: string;
  private readonly model: string;

  constructor(baseUrl?: string, model?: string) {
    this.baseUrl = (baseUrl ?? DEFAULT_BASE_URL).replace(/\/$/, "");
    this.model = model ?? MODEL_NAME;
  }

  capabilities(): EngineCapabilities {
    // embed() is dropped (ADR-12): the CKO already does dense retrieval
    // corpus-wide with provenance, so nothing in this app calls it.
    return { chat: true, transcription: false, tts: false, embeddings: false };
  }

  async complete(opts: CompletionOptions, onToken?: TokenHandler): Promise<string> {
    const res = await this.post("/v1/chat/completions", {
      model: this.model,
      messages: buildMessages(opts),
      stream: true,
      chat_template_kwargs: { enable_thinking: false },
      ...(opts.temperature !== undefined ? { temperature: opts.temperature } : {}),
      ...(opts.maxTokens !== undefined ? { max_tokens: opts.maxTokens } : {}),
    }, opts.signal);

    if (!res.body) throw new EngineError("llama-server returned an empty stream.", "unknown");
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let full = "";

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed.startsWith("data:")) continue;
        const data = trimmed.slice(5).trim();
        if (!data || data === "[DONE]") continue;
        try {
          const json = JSON.parse(data);
          const delta: string | undefined = json.choices?.[0]?.delta?.content;
          if (delta) {
            full += delta;
            onToken?.(delta);
          }
        } catch {
          /* malformed SSE chunk; skip it */
        }
      }
    }
    return full;
  }

  async structured<T>(opts: StructuredOptions<T>): Promise<T> {
    const res = await this.post("/v1/chat/completions", {
      model: this.model,
      messages: buildMessages(opts),
      stream: false,
      chat_template_kwargs: { enable_thinking: false },
      ...(opts.temperature !== undefined ? { temperature: opts.temperature } : {}),
      ...(opts.maxTokens !== undefined ? { max_tokens: opts.maxTokens } : {}),
      response_format: {
        type: "json_schema",
        json_schema: { name: opts.schemaName, schema: opts.schema, strict: true },
      },
    }, opts.signal);

    const json = await res.json();
    const content = json.choices?.[0]?.message?.content;
    if (typeof content !== "string") {
      throw new EngineError("llama-server returned no structured content.", "unknown");
    }
    return JSON.parse(content) as T;
  }

  async transcribe(_audio: Blob, _signal?: AbortSignal): Promise<TranscriptResult> {
    // whisper.cpp runs in media-worker (ADR-13: "a plumbing gap rather than a
    // missing model") but isn't wired to this interface yet.
    throw new EngineError(
      "Local speech-to-text isn't wired up yet. Add a cloud key for transcription.",
      "model_missing",
    );
  }

  async tts(_text: string, _opts: TtsOptions): Promise<Blob> {
    throw new EngineError("Local text-to-speech isn't available (ADR-13: out of scope).", "model_missing");
  }

  async embed(_texts: string[], _signal?: AbortSignal): Promise<number[][]> {
    throw new EngineError(
      "Local embeddings were dropped (ADR-12) — the CKO already does dense retrieval.",
      "unsupported",
    );
  }

  async validate(): Promise<void> {
    let res: Response;
    try {
      res = await fetch(`${this.baseUrl}/health`, { method: "GET" });
    } catch {
      throw unreachable(this.baseUrl);
    }
    if (!res.ok) throw unreachable(this.baseUrl);
  }

  private async post(path: string, body: Record<string, unknown>, signal?: AbortSignal): Promise<Response> {
    let res: Response;
    try {
      res = await fetch(`${this.baseUrl}${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        signal,
      });
    } catch (err) {
      if (err instanceof Error && err.name === "AbortError") throw err;
      throw unreachable(this.baseUrl);
    }
    if (!res.ok) throw unreachable(this.baseUrl);
    return res;
  }
}

function buildMessages(opts: CompletionOptions): Array<{ role: string; content: string }> {
  const out: Array<{ role: string; content: string }> = [];
  if (opts.system) out.push({ role: "system", content: opts.system });
  for (const m of opts.messages as ChatMessage[]) {
    out.push({ role: m.role, content: m.content });
  }
  return out;
}

function unreachable(baseUrl: string): EngineError {
  return new EngineError(
    `The local model server isn't reachable at ${baseUrl}. Check it's running, or switch to a cloud key in Settings.`,
    "model_missing",
  );
}
