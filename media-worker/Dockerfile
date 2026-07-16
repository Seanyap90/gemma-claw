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
COPY backfill.py /app/backfill.py

ENV WHISPER_MODEL=small \
    WHISPER_MODELS_DIR=/models \
    WHISPER_BIN=/opt/whisper.cpp/build/bin/whisper-cli \
    SPOOL_DIR=/spool
EXPOSE 9000
CMD ["python", "/app/server.py"]
