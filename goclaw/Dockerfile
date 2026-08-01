# syntax=docker/dockerfile:1

# ── build stage: compile goclaw from a pinned commit, with our patch ────────
FROM golang:1.25-alpine AS build
RUN apk add --no-cache git
WORKDIR /src
# Pin the exact commits we verified against.
ARG GOCLAW_REF=c24c50ba2d16daff6aa2809b6c1a6f592977ae54
# goclaw's go.mod has `replace github.com/sausheong/cortex => ../cortex`, so the
# cortex module must sit next to the goclaw checkout for the build to resolve.
ARG CORTEX_REF=f9b57da83b5537e6a537fb707da34df0f79c1cea
RUN git clone https://github.com/sausheong/cortex.git cortex \
    && git -C cortex checkout ${CORTEX_REF}
RUN git clone https://github.com/sausheong/goclaw.git goclaw \
    && git -C goclaw checkout ${GOCLAW_REF}
COPY patches/ /patches/
RUN git -C goclaw apply --verbose /patches/0001-memory-autoreload.patch \
    && git -C goclaw apply --verbose /patches/0002-configurable-allowed-origins.patch \
    && git -C goclaw apply --verbose /patches/0003-memory-search-topk.patch \
    && git -C goclaw apply --verbose /patches/0004-frames-static-route.patch \
    && git -C goclaw apply --verbose /patches/0005-frontend-frame-img.patch \
    && git -C goclaw apply --verbose /patches/0006-raise-tool-result-limit.patch \
    && git -C goclaw apply --verbose /patches/0007-detach-run-from-conn.patch \
    && git -C goclaw apply --verbose /patches/0008-persist-session-selection.patch \
    && git -C goclaw apply --verbose /patches/0009-stop-writes-after-conn-lost.patch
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
