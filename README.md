# gemma-openclaw

On-device agent that ingests a YouTube video from a chat box, transcribes it,
stores the transcript in memory, and then answers questions about it — using
**Gemma 4 E4B** served by **llama.cpp**, orchestrated by **[sausheong/goclaw]**,
all in Docker. Config-driven so the same stack lifts onto a bigger GPU by
changing values, not architecture.

[sausheong/goclaw]: https://github.com/sausheong/goclaw

## Architecture

Three containers on one Docker network (`agentnet`):

| Service        | Role                                   | GPU | Port |
|----------------|----------------------------------------|-----|------|
| `llama-server` | Serves Gemma 4 E4B (OpenAI-compat API) | ✅  | 8080 |
| `media-worker` | yt-dlp + whisper.cpp transcription API | ❌  | 9000 (internal) |
| `goclaw`       | Agent harness, web chat, BM25 memory   | ❌  | 18789 |

```
paste URL ─▶ goclaw agent ─▶ bash: transcribe_and_store.sh "<URL>"
                               ├─ media-worker /ingest  (captions ▸ whisper fallback)
                               ├─ llama-server          (constrained {summary,tags})
                               └─ writes memory/entries/<id>-NNN.md  (one file per chunk)
ask a question ─▶ goclaw BM25 retrieves matching chunks ─▶ Gemma answers from them
```

## Prerequisites

- Docker + Compose v2, NVIDIA GPU with `nvidia-container-toolkit`
  (verify: `docker run --rm --gpus all nvidia/cuda:12.6.0-base-ubuntu24.04 nvidia-smi`).
- A Gemma 4 E4B GGUF, in this repo's own `./models/` directory (gitignored,
  provided out-of-band). Fetch it with:
  ```bash
  mkdir -p models
  curl -L https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF/resolve/main/gemma-4-E4B-it-Q4_K_M.gguf \
    -o models/gemma-4-E4B-it-Q4_K_M.gguf
  ```
  `MODEL_DIR` / `LLAMA_MODEL` in `.env` already point at it. Swapping models is a
  `.env` edit only.

## Quick start

```bash
# 1. build all three local images (first llama-server build compiles llama.cpp
#    from source against CUDA 12.1 — ~5-10 min; the others are quick)
docker compose build

# 2. bring the whole stack up
docker compose up -d

# 3. open the chat
xdg-open http://localhost:18789/chat

# paste a YouTube URL to ingest, then ask questions about it.
```

> **Port 18789 already in use?** This machine also runs the standalone `openclaw`
> npm gateway as a systemd *user* service on the same port. Stop it first so the
> container can bind it: `systemctl --user stop openclaw-gateway.service`
> (add `disable` to keep it from respawning on the next login).

Bringing it up in phases (recommended the first time):

```bash
docker compose up -d llama-server            # Phase 1: model server alone
curl localhost:8080/v1/models                #   -> shows "local-model" (8080 is published)
docker compose up -d media-worker            # Phase 3a: transcription API
# media-worker's port 9000 is internal-only; reach it from inside the network:
docker compose exec goclaw curl -sS -X POST http://media-worker:9000/ingest \
     -H 'content-type: application/json' \
     -d '{"url":"https://youtu.be/<id>"}'    #   -> {metadata, transcript, source}
docker compose up -d goclaw                  # Phase 2/4: harness + chat + memory
```

## Configuration

All hardware knobs live in `.env` (a copy of `profile.local-8gb.env`). To move to
a bigger GPU, edit values or switch profiles — **no compose changes**:

```bash
docker compose --env-file profile.big-gpu.env up -d --build
```

| Concern      | local-8gb        | big-gpu          | Changes        |
|--------------|------------------|------------------|----------------|
| Model        | E4B, full GPU    | 12B / 26B-A4B    | `.env` only    |
| Context      | 8K               | 32K              | `.env` only    |
| Whisper      | small, CPU       | large-v3         | `.env` only    |
| Containers   | 3                | 3                | identical      |

Agent behaviour lives in `goclaw/goclaw.json5` (provider, model, tool policy,
exec allowlist, memory) and `goclaw/workspace-default/IDENTITY.md` (routing +
grounding prompt).

SmolVLM2 weights are checksum-pinned via `SMOLVLM_SHA_MODEL`/`SMOLVLM_SHA_MMPROJ`
in `.env` (VA-1) — `init_models.sh`'s `BASE` URL follows HuggingFace's moving
`resolve/main` ref, so the checksum is what actually pins the version.

## Design notes & gotchas (learned from the goclaw source)

- **llama-server is built from source** (`llama/Dockerfile`), not the prebuilt
  `ghcr.io/ggml-org/llama.cpp:server-cuda` image. That image now requires CUDA
  ≥ 12.8 at runtime (`unsatisfied condition: cuda>=12.8`), which this host's driver
  doesn't provide. We compile llama.cpp against `nvidia/cuda:12.1.1-devel` with
  `-DGGML_CUDA_ARCH=89` (Ada / RTX 4060); the binary then runs on any CUDA 12.x
  driver via the NVIDIA container runtime.
- **We build goclaw from a pinned commit with a small patch**
  (`goclaw/patches/0001-memory-autoreload.patch`), because upstream at this commit
  only indexes `memory/entries/` **at startup** — a transcript written mid-session
  would otherwise be invisible until restart. The patch adds an fsnotify watcher
  that re-indexes on change, and raises the bash-tool default timeout to 3600s so
  a slow Whisper run doesn't orphan the tool call. *Always build goclaw with
  `--no-cache` if a stale image predates the pin — a newer cached layer will
  silently ship a different protocol.*
- **`goclaw.json5` keys must be quoted.** Despite the `.json5` name, goclaw only
  strips comments and trailing commas before handing the file to Go's stdlib JSON
  parser — unquoted keys fail with `invalid character 'g' looking for beginning of
  object key string`. Use standard quoted-key JSON.
- **Gemma-4 enrichment needs thinking disabled.** The chat template defaults to a
  visible reasoning channel; left on, the `reasoning_content` exhausts `max_tokens`
  and the schema-constrained JSON answer is truncated (`finish_reason: length`),
  yielding empty `summary`/`tags`. `_model_metadata.sh` sends
  `chat_template_kwargs: {enable_thinking: false}` so the model emits the JSON
  directly. (The main agent chat leaves thinking on — tool-calling works fine there.)
- **Web chat bind**: `gateway.host` is set to `0.0.0.0`. The upstream default
  `127.0.0.1` is unreachable through the published port.
- **Exec allowlist** matches the command **basename** and blocks shell
  metacharacters (`$( )`, backticks, `<()`, `${}`). The model can only ever run
  `transcribe_and_store.sh`; everything else it might emit is rejected.
- **Model name**: llama-server runs with `--alias local-model`; goclaw references
  `llama/local-model`. Keeping the alias fixed means the profile swap never touches
  `goclaw.json5`.
- **yt-dlp is a moving target.** If ingestion suddenly fails on the captions step,
  bump it first: `docker compose exec media-worker pip install -U yt-dlp` (or rebuild).

## Troubleshooting

- **Chat page won't load** — first check nothing else owns port 18789
  (`ss -tlnp | grep 18789`); the host `openclaw-gateway.service` is the usual
  culprit (see Quick start). Then confirm `goclaw` is up and `gateway.host` is
  `0.0.0.0`; `docker compose logs goclaw`.
- **Model replies but never runs the tool** — Gemma tool-calling depends on the
  chat template. Drop an updated Gemma-4 template into `llama/templates/` and add
  `--chat-template-file /templates/<file>` to the llama-server `command`.
- **Enrichment `{summary,tags}` empty** — most often Gemma's thinking channel
  eating the token budget (see design notes); `_model_metadata.sh` disables it. If
  still empty, llama-server may not accept the `response_format: json_schema` shape
  — ingestion still succeeds (transcript is stored), so check `docker compose logs`
  and adjust the script.
- **Whisper never runs / captions always used** — expected when the video has
  English captions (`source: captions` in the entry frontmatter). Test the Whisper
  path with a caption-less video.
- **`nvidia-smi` inside checks**: only `llama-server` should show VRAM use.

## Verify end-to-end

```bash
# after `docker compose up -d`, in the chat:
#   1. paste a captioned URL  -> entry frontmatter shows source: captions
#   2. paste a caption-less URL -> source: whisper
#   3. ask "what did it say about X?" -> answered from chunks, cites [mm:ss]
#   4. ask about something not in any video -> it declines instead of guessing

docker compose exec goclaw ls /home/goclaw/.goclaw/memory/entries/   # chunk files
docker compose exec goclaw sh -c 'cat /home/goclaw/.goclaw/memory/entries/*-001.md'
```
