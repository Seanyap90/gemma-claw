#!/usr/bin/env bash
# Helper (not allowlisted). Constrained metadata generation.
# Prints STRICT JSON {"summary": "...", "tags": ["..."]} on success, or nothing.
# The caller validates the shape and retries / falls back — this script never
# lets a bad model response reach disk.
set -euo pipefail

LLAMA_URL="${LLAMA_URL:-http://llama-server:8080}"
MODEL="${LLAMA_MODEL_NAME:-local-model}"
RAW="${1:?transcript required}"

# Keep the enrichment prompt well inside E4B's context window.
EXCERPT="$(printf '%s' "$RAW" | head -c 8000)"

REQ="$(jq -nc --arg model "$MODEL" --arg text "$EXCERPT" '
{
  model: $model,
  temperature: 0.3,
  max_tokens: 400,
  # Gemma-4 defaults to a visible thinking channel; left on, the reasoning
  # tokens exhaust max_tokens and the JSON answer is truncated (finish=length).
  # Disabling it makes the model emit the schema-constrained JSON directly.
  chat_template_kwargs: { enable_thinking: false },
  messages: [
    { role: "system", content: "You label video transcripts. Respond with JSON only, no prose." },
    { role: "user", content: ("Read this transcript excerpt. Return a JSON object with a 2-3 sentence \"summary\" of the whole video and 3-6 short lowercase topic \"tags\".\n\nTRANSCRIPT:\n" + $text) }
  ],
  response_format: {
    type: "json_schema",
    json_schema: {
      name: "video_meta",
      strict: true,
      schema: {
        type: "object",
        additionalProperties: false,
        properties: {
          summary: { type: "string" },
          tags: { type: "array", items: { type: "string" } }
        },
        required: ["summary", "tags"]
      }
    }
  }
}')"

RESP="$(curl -sS --fail-with-body --max-time 120 \
  -X POST "${LLAMA_URL}/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  --data "$REQ")" || { exit 0; }   # network/HTTP failure -> emit nothing

# The assistant message content is itself the JSON object we asked for.
printf '%s' "$RESP" | jq -r '.choices[0].message.content // empty'
