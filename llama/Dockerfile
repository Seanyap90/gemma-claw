# Build llama-server from source against CUDA 12.1 stubs.
# Compatible with host driver CUDA 12.7 (RTX 4060 Laptop / driver 566.14).
#
# Why build from source: the upstream ghcr.io/ggml-org/llama.cpp:server-cuda
# image now requires CUDA >= 12.8 at runtime, which our driver doesn't satisfy
# (it fails with "unsatisfied condition: cuda>=12.8"). Building against the
# 12.1.1 devel image produces a binary that works on any CUDA 12.x host driver
# via the NVIDIA container runtime.
#
# This mirrors the proven approach in ../account-mgt-agent/services/llama-server.
#
# Why the stub symlink: libggml-cuda.so records a DT_NEEDED for libcuda.so.1
# (versioned). The devel image only ships libcuda.so (unversioned) in the stubs
# directory; without the symlink the final link fails with "undefined reference
# to cuMemCreate" etc. The real libcuda.so.1 is injected by the NVIDIA container
# runtime from the host at run time.
FROM nvidia/cuda:12.1.1-devel-ubuntu22.04 AS builder

RUN apt-get update && apt-get install -y \
    git \
    build-essential \
    cmake \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Optional pin for reproducibility; default builds current llama.cpp master.
ARG LLAMA_CPP_REF=master
RUN git clone https://github.com/ggml-org/llama.cpp.git . \
    && git checkout ${LLAMA_CPP_REF}

# Versioned stub so the linker resolves libcuda.so.1 at build time.
RUN ln -sf /usr/local/cuda/lib64/stubs/libcuda.so \
           /usr/local/cuda/lib64/stubs/libcuda.so.1

# GGML_CUDA_ARCH=89 == Ada Lovelace (RTX 4060 / AD107, sm_89).
RUN cmake -B build \
    -DGGML_CUDA=ON \
    -DGGML_CUDA_ARCH=89 \
    -DCMAKE_EXE_LINKER_FLAGS="-L/usr/local/cuda/lib64/stubs" \
    -DCMAKE_SHARED_LINKER_FLAGS="-L/usr/local/cuda/lib64/stubs"

RUN LD_LIBRARY_PATH=/usr/local/cuda/lib64/stubs:${LD_LIBRARY_PATH:-} \
    cmake --build build --config Release --target llama-server -- -j$(nproc)

# ── runtime stage ────────────────────────────────────────────────────────────
# cudnn8-runtime includes libcublas which llama.cpp CUDA kernels need.
FROM nvidia/cuda:12.1.1-cudnn8-runtime-ubuntu22.04

WORKDIR /app

COPY --from=builder /app/build/bin/llama-server /usr/local/bin/llama-server
# All shared libs produced by the build (libggml-cuda.so, libllama.so, etc.)
COPY --from=builder /app/build/bin/*.so* /usr/local/lib/

# libgomp (OpenMP) for llama.cpp threading; curl for the compose healthcheck.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 \
    curl \
    && rm -rf /var/lib/apt/lists/* \
    && ldconfig

ENV LD_LIBRARY_PATH=/usr/local/lib:${LD_LIBRARY_PATH:-}

EXPOSE 8080
ENTRYPOINT ["llama-server"]
