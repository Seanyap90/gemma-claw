# syntax=docker/dockerfile:1

# ── build stage: compile goclaw from the vendored, pre-patched tree ─────────
# P0-3 (NITRO-CKO-BACKLOG.md): the source used to be cloned from GitHub and
# patched at build time. It is now vendored under vendor/ with patches
# 0001-0009 already applied as commits in this repo's history (see
# vendor/UPSTREAM-REFS.md) -- this build needs no third-party network access.
FROM golang:1.25-alpine AS build
WORKDIR /src
COPY vendor/cortex /src/cortex
COPY vendor/goclaw /src/goclaw
WORKDIR /src/goclaw
RUN CGO_ENABLED=0 go build -ldflags="-s -w" -o /goclaw ./cmd/goclaw

# ── runtime stage: static binary on alpine + the shell tooling our scripts need
FROM alpine:3.21
RUN apk add --no-cache bash curl jq ca-certificates tini \
    && adduser -D -h /home/goclaw goclaw \
    && mkdir -p /home/goclaw/.goclaw/memory/entries /home/goclaw/.goclaw/sessions \
    && chown -R goclaw:goclaw /home/goclaw
COPY --from=build /goclaw /usr/local/bin/goclaw
COPY tools/ /tools/
RUN chmod +x /tools/*.sh
# HOME must be set explicitly: Docker does not derive it from USER, and goclaw
# resolves ~/.goclaw via os.UserHomeDir() ($HOME). PATH lets the model call the
# wrapper by bare name (allowlist matches on basename either way).
ENV HOME=/home/goclaw \
    PATH="/tools:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin"
USER goclaw
WORKDIR /home/goclaw
EXPOSE 18789
ENTRYPOINT ["tini", "--", "goclaw"]
CMD ["start"]
