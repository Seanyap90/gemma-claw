#!/usr/bin/env bash
# make_e2e_fixture.sh
#
# DE2E-B2 (DE2E-BACKLOG.md) — regenerates media-worker/tests_e2e/fixtures/
# from a live corpus. Never hand-edit the fixture files this produces; if the
# source sources disappear or the corpus schema moves, rerun this script,
# don't patch the .md/.json by hand -- index_source() expects exactly what a
# real ingest/correction writes.
#
# What this does, all via real production write paths (never fabricated):
#   1. Copies entries/frames for two fixed sources out of SOURCE_CONTAINER
#      (one visual+transcript source, one transcript-only).
#   2. Loads them into a throwaway container on a fresh volume, reindexes.
#   3. Seeds ONE correction on the transcript-only source via the real
#      POST /correct write path (the live corpus has zero corrections, and
#      DE2E-SPEC.md row 9 has nothing to observe without one).
#   4. Filters SOURCE_CONTAINER's real /artifacts/export down to just the
#      notes/folders/cards/chat already tied to these two sources -- a real
#      artifacts.db slice, not a hand-built one.
#   5. Tears the throwaway container/volumes down.
#
# Requires SOURCE_CONTAINER (default: media-worker) to be running and
# healthy, with entries for VISUAL_SOURCE_ID and TRANSCRIPT_SOURCE_ID already
# ingested and reindexed. Safe against a live system: read-only against
# SOURCE_CONTAINER (docker cp out, and one authenticated HTTP GET), all
# writes happen in the throwaway container.
set -euo pipefail

SOURCE_CONTAINER="${SOURCE_CONTAINER:-media-worker}"
VISUAL_SOURCE_ID="${VISUAL_SOURCE_ID:-l9_UDSaiFj4}"
TRANSCRIPT_SOURCE_ID="${TRANSCRIPT_SOURCE_ID:-srINQe3iB14}"
CORRECTION_CHUNK_INDEX="${CORRECTION_CHUNK_INDEX:-2}"
CORRECTION_ORIGINAL_TEXT="${CORRECTION_ORIGINAL_TEXT:-[01:12] passed this exam back in 2021 and 2024.}"
CORRECTION_TEXT="${CORRECTION_TEXT:-[01:12] passed this exam back in 2021 and 2024 (DE2E fixture correction).}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FIXTURES_DIR="$REPO_ROOT/media-worker/tests_e2e/fixtures"
SCRATCH_CONTAINER="de2e-fixture-build"
SCRATCH_VOLUME="de2e_fixture_build_memory"
SCRATCH_PORT="${SCRATCH_PORT:-19099}"
SCRATCH_KEY="de2e-fixture-build-key"

cleanup() {
  docker rm -f "$SCRATCH_CONTAINER" >/dev/null 2>&1 || true
  docker volume rm "$SCRATCH_VOLUME" >/dev/null 2>&1 || true
}
trap cleanup EXIT

if ! docker inspect -f '{{.State.Running}}' "$SOURCE_CONTAINER" >/dev/null 2>&1; then
  echo "ERROR: SOURCE_CONTAINER '$SOURCE_CONTAINER' is not running" >&2
  exit 1
fi
SOURCE_API_KEY="$(docker exec "$SOURCE_CONTAINER" printenv MEDIA_WORKER_API_KEY | tr -d '\r')"

echo "== staging entries/frames out of $SOURCE_CONTAINER =="
TMPD="$(mktemp -d)"
mkdir -p "$TMPD/frames/$VISUAL_SOURCE_ID"
for f in $(docker exec "$SOURCE_CONTAINER" sh -c "ls /home/goclaw/.goclaw/memory/entries/${VISUAL_SOURCE_ID}-*.md /home/goclaw/.goclaw/memory/entries/${VISUAL_SOURCE_ID}-manifest.json"); do
  docker cp "$SOURCE_CONTAINER:$f" "$TMPD/"
done
for f in $(docker exec "$SOURCE_CONTAINER" sh -c "ls /home/goclaw/.goclaw/memory/entries/${TRANSCRIPT_SOURCE_ID}-*.md /home/goclaw/.goclaw/memory/entries/${TRANSCRIPT_SOURCE_ID}-manifest.json"); do
  docker cp "$SOURCE_CONTAINER:$f" "$TMPD/"
done
for f in $(docker exec "$SOURCE_CONTAINER" sh -c "ls /home/goclaw/.goclaw/memory/frames/${VISUAL_SOURCE_ID}/*.jpg" 2>/dev/null || true); do
  docker cp "$SOURCE_CONTAINER:$f" "$TMPD/frames/$VISUAL_SOURCE_ID/"
done
echo "staged $(ls "$TMPD"/*.md "$TMPD"/*.json 2>/dev/null | wc -l) entry/manifest files, $(ls "$TMPD/frames/$VISUAL_SOURCE_ID" 2>/dev/null | wc -l) frames"

echo "== building artifacts snapshot slice from $SOURCE_CONTAINER =="
FULL_EXPORT="$TMPD/full_export.json"
curl -fsS -H "X-API-Key: $SOURCE_API_KEY" "http://localhost:$(docker port "$SOURCE_CONTAINER" 9000/tcp | head -1 | cut -d: -f2)/artifacts/export" -o "$FULL_EXPORT" \
  || { echo "ERROR: could not reach $SOURCE_CONTAINER's published port for /artifacts/export" >&2; exit 1; }
python3 - "$FULL_EXPORT" "$VISUAL_SOURCE_ID" "$TRANSCRIPT_SOURCE_ID" "$FIXTURES_DIR/artifacts_snapshot.json" <<'PYEOF'
import json, sys
full_path, sid_a, sid_b, out_path = sys.argv[1:5]
with open(full_path) as f:
    full = json.load(f)
wanted = {sid_a, sid_b}
notes = [n for n in full["notes"] if n.get("sourceId") in wanted]
note_ids = {n["id"] for n in notes}
folder_ids = {n.get("folderId") for n in notes if n.get("folderId")}
folders = [fo for fo in full["folders"] if fo["id"] in folder_ids]
cards = [c for c in full["cards"] if c.get("noteId") in note_ids]
chat = [c for c in full["chat"] if c.get("noteId") in note_ids]
snapshot = {"kind": "knowledgeos-artifacts-snapshot", "version": 1,
            "notes": notes, "folders": folders, "cards": cards, "chat": chat}
with open(out_path, "w") as f:
    json.dump(snapshot, f, indent=2, sort_keys=True)
print(f"notes={len(notes)} folders={len(folders)} cards={len(cards)} chat={len(chat)}")
PYEOF

echo "== bringing up throwaway container on a fresh volume (no GPU) =="
docker volume create "$SCRATCH_VOLUME" >/dev/null
docker rm -f "$SCRATCH_CONTAINER" >/dev/null 2>&1 || true
docker run -d --name "$SCRATCH_CONTAINER" \
  -e MEDIA_WORKER_API_KEY="$SCRATCH_KEY" -e MEDIA_WORKER_REQUIRE_AUTH=1 \
  -e INGEST_VISUAL=0 -e CKO_WRITER=media-worker -e CKO_CORRECTIONS=1 \
  -e CKO_LEVEL1A=0 -e CKO_LEVEL1B=0 -e DIGEST_WINDOWED=1 \
  -v "$SCRATCH_VOLUME:/home/goclaw/.goclaw/memory" \
  -p "$SCRATCH_PORT:9000" \
  gemma-openclaw-media-worker:latest >/dev/null
for _ in $(seq 1 30); do
  curl -fsS "http://localhost:$SCRATCH_PORT/health" >/dev/null 2>&1 && break
  sleep 1
done

docker exec "$SCRATCH_CONTAINER" mkdir -p "/home/goclaw/.goclaw/memory/entries" "/home/goclaw/.goclaw/memory/frames/$VISUAL_SOURCE_ID"
for f in "$TMPD"/*.md "$TMPD"/*.json; do
  [ "$(basename "$f")" = "full_export.json" ] && continue
  docker cp "$f" "$SCRATCH_CONTAINER:/home/goclaw/.goclaw/memory/entries/"
done
for f in "$TMPD/frames/$VISUAL_SOURCE_ID"/*.jpg; do
  [ -e "$f" ] && docker cp "$f" "$SCRATCH_CONTAINER:/home/goclaw/.goclaw/memory/frames/$VISUAL_SOURCE_ID/"
done

echo "== reindexing =="
curl -fsS -X POST -H "X-API-Key: $SCRATCH_KEY" "http://localhost:$SCRATCH_PORT/reindex_all"; echo

echo "== seeding the fixture correction on $TRANSCRIPT_SOURCE_ID chunk $CORRECTION_CHUNK_INDEX =="
curl -fsS -X POST -H "X-API-Key: $SCRATCH_KEY" -H "Content-Type: application/json" \
  "http://localhost:$SCRATCH_PORT/correct" -d "$(python3 -c "
import json
print(json.dumps({
  'source_id': '$TRANSCRIPT_SOURCE_ID', 'content_type': 'transcript',
  'original_text': '''$CORRECTION_ORIGINAL_TEXT''',
  'corrected_text': '''$CORRECTION_TEXT''',
  'reason': 'DE2E-B2 seeded fixture correction for row 9 characterization',
  'author': 'de2e-fixture', 'version': 'de2e-fixture-v1',
}))
")"; echo

echo "== copying the built entries + corrections + frames into the repo fixture dir =="
mkdir -p "$FIXTURES_DIR/entries" "$FIXTURES_DIR/frames/$VISUAL_SOURCE_ID"
rm -f "$FIXTURES_DIR"/entries/*.md "$FIXTURES_DIR"/entries/*.json
for f in "$TMPD"/*.md "$TMPD"/*.json; do
  [ "$(basename "$f")" = "full_export.json" ] && continue
  cp "$f" "$FIXTURES_DIR/entries/"
done
docker cp "$SCRATCH_CONTAINER:/home/goclaw/.goclaw/memory/entries/${TRANSCRIPT_SOURCE_ID}-corrections.json" "$FIXTURES_DIR/entries/"
for f in "$TMPD/frames/$VISUAL_SOURCE_ID"/*.jpg; do
  [ -e "$f" ] && cp "$f" "$FIXTURES_DIR/frames/$VISUAL_SOURCE_ID/"
done

rm -rf "$TMPD"
echo "== done =="
du -sh "$FIXTURES_DIR"
find "$FIXTURES_DIR" -type f | wc -l
echo "files in $FIXTURES_DIR"
