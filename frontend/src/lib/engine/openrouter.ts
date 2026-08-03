/* OpenRouter implementation of the Engine interface. Cloud mode, provider "openrouter".
   OpenRouter is an OpenAI-compatible `/chat/completions` provider.
   It has no first-party transcription/TTS/embeddings endpoints (v1 scope),
   so those three methods throw a friendly "unsupported" EngineError. */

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

const BASE_URL = "https://openrouter.ai/api/v1";

const UNSUPPORTED_MESSAGE =
  "OpenRouter does not support this operation; use an OpenAI key or local models.";

export class OpenRouterEngine implements Engine {
  readonly mode = "cloud" as const;
  readonly provider = "openrouter" as const;

  constructor(
    private readonly apiKey: string,
    private readonly modelOverride?: string,
  ) {}

  capabilities(): EngineCapabilities {
    return { chat: true, transcription: false, tts: false, embeddings: false };
  }

  async complete(opts: CompletionOptions, onToken?: TokenHandler): Promise<string> {
    const res = await this.post("/chat/completions", {
      model: this.resolveModel(opts.tier),
      messages: buildMessages(opts),
      stream: true,
      ...(opts.temperature !== undefined ? { temperature: opts.temperature } : {}),
      ...(opts.maxTokens !== undefined ? { max_tokens: opts.maxTokens } : {}),
    }, opts.signal);

    if (!res.body) throw new EngineError("OpenRouter returned an empty stream.", "unknown");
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
    const res = await this.post("/chat/completions", {
      model: this.resolveModel(opts.tier),
      messages: buildMessages(opts),
      stream: false,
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
      throw new EngineError("OpenRouter returned no structured content.", "unknown");
    }
    return JSON.parse(content) as T;
  }

  async transcribe(_audio: Blob, _signal?: AbortSignal): Promise<TranscriptResult> {
    throw new EngineError(UNSUPPORTED_MESSAGE, "unsupported");
  }

  async tts(_text: string, _opts: TtsOptions): Promise<Blob> {
    throw new EngineError(UNSUPPORTED_MESSAGE, "unsupported");
  }

  async embed(_texts: string[], _signal?: AbortSignal): Promise<number[][]> {
    throw new EngineError(UNSUPPORTED_MESSAGE, "unsupported");
  }

  async validate(): Promise<void> {
    let res: Response;
    try {
      // TODO: confirm cheapest auth-gated endpoint
      res = await fetch(`${BASE_URL}/key`, {
        method: "GET",
        headers: this.headers(),
      });
    } catch (err) {
      throw toNetworkError(err);
    }
    if (res.status === 401) throw new EngineError("Invalid OpenRouter API key.", "auth");
    if (!res.ok) {
      /* Fallback to a minimal POST if the key endpoint is unavailable. */
      try {
        res = await fetch(`${BASE_URL}/chat/completions`, {
          method: "POST",
          headers: this.headers(),
          body: JSON.stringify({
            model: this.resolveModel("fast"),
            messages: [{ role: "user", content: "hi" }],
            max_tokens: 1,
          }),
        });
      } catch (err) {
        throw toNetworkError(err);
      }
      if (res.status === 401) throw new EngineError("Invalid OpenRouter API key.", "auth");
      if (!res.ok) throw await mapError(res);
    }
  }

  private resolveModel(_tier?: "fast" | "strong"): string {
    /* Default to a free-tier model (0 cost, no credits required) so a fresh
       OpenRouter key works out of the box instead of 402ing on paid models.
       nvidia/nemotron-3-super-120b-a12b:free: 262K context (long lecture
       transcripts), 120B/12B-active MoE, supports response_format structured
       output. */
    return this.modelOverride ?? "nvidia/nemotron-3-super-120b-a12b:free";
  }

  private headers(): Record<string, string> {
    return {
      "Content-Type": "application/json",
      Authorization: `Bearer ${this.apiKey}`,
      "HTTP-Referer": "https://knowledgeos.app",
      "X-Title": "KnowledgeOS",
    };
  }

  /* Shared POST helper: sends JSON, handles network failure + non-2xx mapping. */
  private async post(path: string, body: Record<string, unknown>, signal?: AbortSignal): Promise<Response> {
    let res: Response;
    try {
      res = await fetch(`${BASE_URL}${path}`, {
        method: "POST",
        headers: this.headers(),
        body: JSON.stringify(body),
        signal,
      });
    } catch (err) {
      throw toNetworkError(err);
    }
    if (!res.ok) throw await mapError(res);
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

/* User-initiated cancellation should surface as a native AbortError, not get
   reinterpreted as a network failure. */
function toNetworkError(err: unknown): EngineError {
  if (err instanceof Error && err.name === "AbortError") throw err;
  const message = err instanceof Error ? err.message : "Network request failed.";
  return new EngineError(message, "network");
}

async function mapError(res: Response): Promise<EngineError> {
  let message = res.statusText || "OpenRouter request failed.";
  let code: string | undefined;
  let type: string | undefined;
  try {
    const body = await res.json();
    if (body?.error?.message) message = body.error.message;
    code = body?.error?.code;
    type = body?.error?.type;
  } catch {
    /* body wasn't JSON */
  }
  /* OpenRouter may return HTTP 429 for rate limits and quota exhaustion — check
     the error code first so quota errors aren't misreported as rate_limit. */
  if (code === "insufficient_quota" || type === "insufficient_quota") {
    return new EngineError(message, "quota");
  }
  if (
    code === "model_not_found" ||
    /model_not_found|does not exist/i.test(message)
  ) {
    return new EngineError(
      `${message} — check the model ID at openrouter.ai/docs/models.`,
      "model_missing",
    );
  }
  if (res.status === 401) return new EngineError(message, "auth");
  if (res.status === 429) return new EngineError(message, "rate_limit");
  if (res.status === 403) return new EngineError(message, "model_missing");
  return new EngineError(message, "unknown");
}
