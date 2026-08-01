#!/usr/bin/env bash
# Helper (not allowlisted). Constrained per-chunk transcript extraction (CKO
# Phase D, D1). Mirrors _model_metadata.sh's proven pattern exactly: strict
# json_schema output, thinking channel disabled (Gemma Limitations §4), bounded
# input (§5). One call per invocation -- the caller (_write_memory_entries.sh)
# owns the retry-once-then-empty policy (I-CKO3), matching how
# transcribe_and_store.sh already retries _model_metadata.sh once.
#
# Schema is entities/commands/code_blocks/keywords, named explicitly in
# CKO.md's "Gemma Limitations #3" as the field set to reuse this mechanism
# for -- not a "definition" field: AC-7's enumeration test ("every definition
# in this source") is answered by deterministic, complete per-chunk
# enumeration of these fields, which BM25 ranking cannot certify as complete
# even when it can rank relevant chunks.
#
# Prints STRICT JSON {"entities":[...],"commands":[...],"code_blocks":[...],
# "keywords":[...]} on success, or nothing on any failure -- the caller
# validates the shape and never lets a bad response reach disk (I-CKO3).
set -euo pipefail

LLAMA_URL="${LLAMA_URL:-http://llama-server:8080}"
MODEL="${LLAMA_MODEL_NAME:-local-model}"
CHUNK="${1:?transcript chunk text required}"

# Chunks are already ~200 words (CHUNK_WORDS default) by construction, but cap
# defensively -- Gemma Limitations §5: context budget is shared and non-trivial
# even at today's much smaller compile-time call sizes.
EXCERPT="$(printf '%s' "$CHUNK" | head -c 4000)"

REQ="$(jq -nc --arg model "$MODEL" --arg text "$EXCERPT" '
{
  model: $model,
  temperature: 0.3,
  max_tokens: 500,
  # Gemma-4 defaults to a visible thinking channel; left on, reasoning tokens
  # exhaust max_tokens before the JSON answer is emitted (Gemma Limitations §4).
  chat_template_kwargs: { enable_thinking: false },
  messages: [
    { role: "system", content: "You extract structured facts from a video transcript excerpt. Respond with JSON only, no prose." },
    { role: "user", content: ("Read this transcript excerpt from one segment of a video. Extract, verbatim where possible: named technical entities (products, API objects, identifiers), commands (shell/CLI/code commands mentioned), code_blocks (any code, config, or syntax examples spoken or shown), and keywords (technical terms introduced or explained). Leave any field as an empty array if the excerpt has none -- never invent content that is not in the excerpt.\n\nTRANSCRIPT EXCERPT:\n" + $text) }
  ],
  response_format: {
    type: "json_schema",
    json_schema: {
      name: "transcript_facts",
      strict: true,
      schema: {
        type: "object",
        additionalProperties: false,
        properties: {
          entities: { type: "array", items: { type: "string" } },
          commands: { type: "array", items: { type: "string" } },
          code_blocks: { type: "array", items: { type: "string" } },
          keywords: { type: "array", items: { type: "string" } }
        },
        required: ["entities", "commands", "code_blocks", "keywords"]
      }
    }
  }
}')"

RESP="$(curl -sS --fail-with-body --max-time 120 \
  -X POST "${LLAMA_URL}/v1/chat/completions" \
  -H 'Content-Type: application/json' \
  --data "$REQ")" || { exit 0; }   # network/HTTP failure -> emit nothing

printf '%s' "$RESP" | jq -r '.choices[0].message.content // empty'
