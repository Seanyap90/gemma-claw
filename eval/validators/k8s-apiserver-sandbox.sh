#!/usr/bin/env bash
# PARKED (2026-12-16): optional per-topic validator for the spec-conformance suite (eval/replay/sim/spec-conformance.json),
# Kubernetes turns only. Labels come from the suite's frozen rubric, adjudicated by reading; this script is never the
# foundation of the measurement, and other topics need no equivalent. Never smoke-tested: the first run was stopped.
# Throwaway Kubernetes API server (etcd + kube-apiserver, no nodes, no controllers).
# It evaluates RBAC, validates objects server-side and resolves imperative `kubectl create` commands. It cannot run
# pods, so it cannot check NetworkPolicy connectivity (only that a policy is valid).
#   eval/validators/k8s-apiserver-sandbox.sh up | down | env
# Binds 127.0.0.1:16443 only. Containers: cka-oracle-etcd, cka-oracle-apiserver (never touches production containers).
set -euo pipefail
K8S=v1.32.2
ETCD=3.5.21-0
DIR="$(cd "$(dirname "$0")/../.." && pwd)/eval/runs/k8s-sandbox"
NET=cka-oracle-net
PORT=16443

up() {
  mkdir -p "$DIR"
  if [ ! -f "$DIR/sa.key" ]; then
    openssl genrsa -out "$DIR/sa.key" 2048 2>/dev/null
    openssl rsa -in "$DIR/sa.key" -pubout -out "$DIR/sa.pub" 2>/dev/null
    TOKEN=$(openssl rand -hex 16)
    echo "$TOKEN,oracle-admin,oracle-admin,system:masters" > "$DIR/tokens.csv"
    echo "$TOKEN" > "$DIR/token"
    chmod 644 "$DIR"/*   # the apiserver runs as non-root inside its container
  fi
  docker network inspect $NET >/dev/null 2>&1 || docker network create $NET >/dev/null
  docker rm -f cka-oracle-etcd cka-oracle-apiserver >/dev/null 2>&1 || true
  docker run -d --name cka-oracle-etcd --network $NET --tmpfs /var/lib/etcd:size=256m \
    registry.k8s.io/etcd:$ETCD etcd --data-dir=/var/lib/etcd \
    --listen-client-urls=http://0.0.0.0:2379 --advertise-client-urls=http://cka-oracle-etcd:2379 >/dev/null
  docker run -d --name cka-oracle-apiserver --network $NET -p 127.0.0.1:$PORT:6443 -v "$DIR":/k:ro \
    registry.k8s.io/kube-apiserver:$K8S kube-apiserver \
    --etcd-servers=http://cka-oracle-etcd:2379 --secure-port=6443 --cert-dir=/tmp/certs \
    --service-account-issuer=https://kubernetes.default.svc --service-account-key-file=/k/sa.pub \
    --service-account-signing-key-file=/k/sa.key --token-auth-file=/k/tokens.csv \
    --authorization-mode=RBAC --service-cluster-ip-range=10.96.0.0/12 >/dev/null
  for _ in $(seq 60); do
    if kubectl --server=https://127.0.0.1:$PORT --insecure-skip-tls-verify --token="$(cat "$DIR/token")" \
         get --raw /readyz >/dev/null 2>&1; then echo "sandbox ready on 127.0.0.1:$PORT"; return 0; fi
    sleep 1
  done
  echo "sandbox did not become ready" >&2; docker logs --tail 20 cka-oracle-apiserver >&2; exit 1
}

down() {
  docker rm -f cka-oracle-etcd cka-oracle-apiserver >/dev/null 2>&1 || true
  docker network rm $NET >/dev/null 2>&1 || true
  echo "sandbox removed"
}

env_() { echo "--server=https://127.0.0.1:$PORT --insecure-skip-tls-verify --token=$(cat "$DIR/token")"; }

case "${1:-}" in up) up ;; down) down ;; env) env_ ;; *) echo "usage: $0 up|down|env" >&2; exit 2 ;; esac
