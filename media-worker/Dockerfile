# Build stage 1: GPU-capable + native-ISA llama-server for SmolVLM2
# Mirrors llama/Dockerfile: CUDA 12.1.1-devel base, GGML_CUDA_ARCH=89 for RTX 4060.
FROM nvidia/cuda:12.1.1-devel-ubuntu22.04 AS llama-build
RUN apt-get update && apt-get install -y --no-install-recommends git cmake build-essential \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git clone --depth 1 https://github.com/ggml-org/llama.cpp . && \
    ln -sf /usr/local/cuda/lib64/stubs/libcuda.so \
           /usr/local/cuda/lib64/stubs/libcuda.so.1
RUN cmake -B build . -DCMAKE_BUILD_TYPE=Release \
      -DGGML_CUDA=ON -DGGML_CUDA_ARCH=89 \
      -DCMAKE_EXE_LINKER_FLAGS="-L/usr/local/cuda/lib64/stubs" \
      -DCMAKE_SHARED_LINKER_FLAGS="-L/usr/local/cuda/lib64/stubs" && \
    LD_LIBRARY_PATH=/usr/local/cuda/lib64/stubs:${LD_LIBRARY_PATH:-} \
    cmake --build build --target llama-server -j"$(nproc)"

# GPU-capable transcription worker: yt-dlp (captions/audio) + whisper.cpp (fallback).
# Runtime stage includes CUDA libraries and libgomp for GPU-accelerated SmolVLM2.
FROM nvidia/cuda:12.1.1-cudnn8-runtime-ubuntu22.04

# jammy ships Python 3.10 as `python3` and provides no bare `python`; the build
# steps below invoke `python`, so python-is-python3 supplies that symlink.
RUN apt-get update && apt-get install -y --no-install-recommends \
      python3 python3-pip python-is-python3 \
      git build-essential cmake ffmpeg curl ca-certificates \
      libgomp1 \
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
COPY artifacts.py /app/artifacts.py
COPY capabilities/ /app/capabilities/
# IV2-0-1/IV2-0-3/IV2-2-1/IV2-2-2 (INGESTION-V2-BACKLOG.md): the locator
# ladder module and the fetcher/extractor packages server.py imports.
COPY locator.py /app/locator.py
# DD-1 (DD-BACKLOG.md): the `decide` core server.py imports for /v1/systemone.
COPY decide.py /app/decide.py
# correction-anchors: pure resolver server.py imports at module load, keeping
# corrections attached to their text across re-ingest chunk_index renumbering.
COPY correction_anchors.py /app/correction_anchors.py
COPY fetchers/ /app/fetchers/
COPY extractors/ /app/extractors/
# IV2-3-2: pdf_born's fetcher (fetchers/) and extractor dispatch
# (extractors/pdf_born.py, docx.py, ppt.py) are already picked up by the
# directory-wide COPYs above.
COPY requirements.txt constraints.txt /app/
# constraints.txt pins every package to the live image's versions (reproducible rebuilds).
RUN pip install --no-cache-dir -r /app/requirements.txt -c /app/constraints.txt
# Same-container pure-function regression suites (CKO A2), run via
# `docker exec media-worker python3 /app/test_*.py` -- not imported by
# server.py, but kept in the image so that workflow needs no extra step.
COPY test_retrieval_units.py test_locator_units.py test_registry_units.py \
     test_fetchers_article_units.py test_extractors_article_units.py \
     test_extractors_pdf_born_units.py test_extractors_docx_units.py \
     test_extractors_ppt_units.py test_fetchers_pdf_born_units.py \
     test_manifest_validation_units.py test_capability_promotion_stale_units.py \
     test_decide_units.py test_diagnosis_units.py test_diagnosis_cli_units.py \
     test_correction_anchors_units.py test_correction_anchors_server_units.py \
     test_visual_fallback_units.py test_interpret_paste_units.py test_diagnosis_recency_units.py /app/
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

ENV LD_LIBRARY_PATH=/usr/local/lib:${LD_LIBRARY_PATH:-} \
    WHISPER_MODEL=small \
    WHISPER_MODELS_DIR=/models \
    WHISPER_BIN=/opt/whisper.cpp/build/bin/whisper-cli \
    SPOOL_DIR=/spool
EXPOSE 9000
CMD ["/app/entrypoint.sh"]
