# Build stage 1: CPU-only llama-server for SmolVLM2 (no CUDA, no native ISA)
FROM python:3.12-slim AS llama-build
RUN apt-get update && apt-get install -y --no-install-recommends git cmake build-essential \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 https://github.com/ggml-org/llama.cpp /src && \
    cmake -B /src/build /src -DCMAKE_BUILD_TYPE=Release \
      -DGGML_CUDA=OFF -DGGML_NATIVE=OFF && \
    cmake --build /src/build --target llama-server -j"$(nproc)"

# CPU-only transcription worker: yt-dlp (captions/audio) + whisper.cpp (fallback).
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      git build-essential cmake ffmpeg curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Build whisper.cpp as a self-contained static CLI (no shared-lib RPATH issues).
WORKDIR /opt
RUN git clone --depth 1 https://github.com/ggml-org/whisper.cpp.git \
    && cd whisper.cpp \
    && cmake -B build -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF \
    && cmake --build build -j"$(nproc)" --config Release --target whisper-cli \
    && test -x build/bin/whisper-cli

RUN pip install --no-cache-dir yt-dlp flask

WORKDIR /app
COPY server.py /app/server.py
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
RUN python -c "import sqlite3, sqlite_vec; c=sqlite3.connect(':memory:'); \
    c.enable_load_extension(True); sqlite_vec.load(c); \
    c.execute('CREATE VIRTUAL TABLE t USING fts5(x)')"     # FTS5 + vec both present
RUN python -c "from sentence_transformers import SentenceTransformer as S; \
    S('all-MiniLM-L6-v2')"                                 # bake weights into the image
COPY backfill.py /app/backfill.py
COPY --from=llama-build /src/build/bin/llama-server /usr/local/bin/llama-server
COPY --from=llama-build /src/build/bin/*.so* /usr/local/lib/
RUN ldconfig
COPY init_models.sh entrypoint.sh /app/
RUN chmod +x /app/init_models.sh /app/entrypoint.sh

ENV WHISPER_MODEL=small \
    WHISPER_MODELS_DIR=/models \
    WHISPER_BIN=/opt/whisper.cpp/build/bin/whisper-cli \
    SPOOL_DIR=/spool
EXPOSE 9000
CMD ["/app/entrypoint.sh"]
