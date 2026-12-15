#!/usr/bin/env bash
# Remote access to the KnowledgeOS frontend through a Cloudflare quick tunnel, behind a password gate.
#
#   internet -> Cloudflare (random https://*.trycloudflare.com) -> cloudflared -> gate (Caddy, password) -> vite :5173
#
# Why a gate: the app has no login and its /cko, /agent and /llm proxies add the media-worker key server-side, so anyone
# who reaches the app borrows it. The gate's port is published on 127.0.0.1 only, so the tunnel is the ONLY way in from outside.
# Nothing in the app is changed. Everything this script creates lives in $STATE (outside the repo) and one container.
#
#   start       start gate + tunnel, print the URL (the URL changes every start)
#   stop        stop tunnel + gate (the kill switch; the app is untouched)
#   status      what is running, the URL, and whether the gate really demands a password
#   password    print the password (only when you ask)
#   rotate      new password, effective immediately (restarts the gate)
#   gate-only   start just the gate on 127.0.0.1:5180 (to test locally, no tunnel)
#   uninstall   stop everything and delete $STATE (the Caddy image stays; `docker rmi caddy:2-alpine` removes it)
set -euo pipefail
STATE="${KOS_REMOTE_STATE:-$HOME/.knowledgeos-remote}"
APP_HOST_CHECK="${KOS_APP_CHECK:-127.0.0.1:5173}"      # where THIS shell reaches the app
APP="${KOS_APP_URL:-host.docker.internal:5173}"       # where the gate container reaches it
GATE_PORT="${KOS_GATE_PORT:-5180}"
USER_NAME="kos"
NAME="knowledgeos-gate"
IMG="caddy:2-alpine"
mkdir -p "$STATE"; chmod 700 "$STATE"

pw() { [ -s "$STATE/password" ] || { umask 077; openssl rand -base64 24 | tr -d '/+=' | cut -c1-24 > "$STATE/password"; }; cat "$STATE/password"; }

write_caddyfile() {
  local hash; hash=$(docker run --rm "$IMG" caddy hash-password --plaintext "$(pw)")
  ( umask 077; cat > "$STATE/Caddyfile" <<CADDY
{
  admin off
  auto_https off
}
:$GATE_PORT {
  basic_auth {
    $USER_NAME $hash
  }
  header {
    -Server
    X-Robots-Tag "noindex, nofollow"
  }
  # vite refuses unknown Host names; present the one it always accepts so the app needs no change
  reverse_proxy $APP {
    header_up Host 127.0.0.1:5173
  }
}
CADDY
  )
}

gate_up() { docker ps --format '{{.Names}}' | grep -qx "$NAME"; }

start_gate() {
  curl -fsS -o /dev/null "http://$APP_HOST_CHECK/" || { echo "The app is not answering on $APP_HOST_CHECK; start it first." >&2; exit 1; }
  gate_up && docker rm -f "$NAME" >/dev/null
  write_caddyfile
  docker run -d --name "$NAME" --restart no --add-host host.docker.internal:host-gateway -p "127.0.0.1:$GATE_PORT:$GATE_PORT" -v "$STATE/Caddyfile:/etc/caddy/Caddyfile:ro" "$IMG" >/dev/null
  for _ in $(seq 1 20); do curl -s -o /dev/null "http://127.0.0.1:$GATE_PORT/" && break; sleep 0.5; done
  local code; code=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$GATE_PORT/")
  [ "$code" = "401" ] || { echo "Gate check failed: expected 401 without a password, got $code. Stopping." >&2; docker rm -f "$NAME" >/dev/null; exit 1; }
}

tunnel_pid() { [ -f "$STATE/tunnel.pid" ] && kill -0 "$(cat "$STATE/tunnel.pid")" 2>/dev/null && cat "$STATE/tunnel.pid"; }

start_tunnel() {
  tunnel_pid >/dev/null && return 0
  : > "$STATE/tunnel.log"
  nohup cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$GATE_PORT" > "$STATE/tunnel.log" 2>&1 &
  echo $! > "$STATE/tunnel.pid"
  for _ in $(seq 1 40); do grep -qo 'https://[a-z0-9-]*\.trycloudflare\.com' "$STATE/tunnel.log" && break; sleep 0.5; done
  grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' "$STATE/tunnel.log" | head -1 > "$STATE/url" || true
}

stop_all() {
  if pid=$(tunnel_pid); then kill "$pid" 2>/dev/null || true; fi
  rm -f "$STATE/tunnel.pid" "$STATE/url"
  gate_up && docker rm -f "$NAME" >/dev/null || true
}

case "${1:-help}" in
  start)
    start_gate; start_tunnel
    url=$(cat "$STATE/url" 2>/dev/null || true)
    [ -n "$url" ] || { echo "The tunnel did not give a URL; see $STATE/tunnel.log. Stopping." >&2; stop_all; exit 1; }
    echo "Remote URL : $url"
    echo "Login      : user '$USER_NAME', password from: $0 password"
    echo "Stop with  : $0 stop"
    ;;
  gate-only) start_gate; echo "Gate on http://127.0.0.1:$GATE_PORT (user '$USER_NAME')";;
  stop) stop_all; echo "Remote access stopped. The app itself was not touched.";;
  status)
    if gate_up; then echo "gate    : running on 127.0.0.1:$GATE_PORT ($(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$GATE_PORT/") without a password; 401 is correct)"; else echo "gate    : stopped"; fi
    if tunnel_pid >/dev/null; then echo "tunnel  : running, $(cat "$STATE/url" 2>/dev/null)"; else echo "tunnel  : stopped"; fi;;
  password) pw;;
  rotate) rm -f "$STATE/password"; pw >/dev/null; if gate_up; then start_gate; fi; echo "New password set. Show it with: $0 password";;
  uninstall) stop_all; rm -rf "$STATE"; echo "Removed $STATE and the gate container.";;
  *) sed -n '2,19p' "$0";;
esac
