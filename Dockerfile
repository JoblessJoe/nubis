# Nubis: CPU build by default (~7 GB). The :cuda image is built with
#   --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu126 (falls back to CPU without a GPU)
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.9.5 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_LINK_MODE=copy UV_HTTP_TIMEOUT=600 UV_CONCURRENT_DOWNLOADS=12 UV_CONCURRENT_INSTALLS=12 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    HF_HOME=/opt/hf

# torch from the PyTorch index first (cu126 still ships sm_75 kernels for older GPUs like the GTX 1660),
# then the locked deps without the lockfile's CUDA 13 stack (torch cu126 brings its own CUDA 12)
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
# torch gets its own layer before the lockfile is copied: a dependency change then rebuilds
# and re-exports only the small layer below, not the ~3 GB torch + CUDA one.
# Cache mounts keep downloads (torch + CUDA ~3 GB, models) between builds
RUN --mount=type=cache,target=/root/.cache/uv \
    uv venv /opt/venv \
 && uv pip install --python /opt/venv/bin/python torch==2.14.1 --index-url ${TORCH_INDEX}
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv export --frozen --no-dev --no-hashes --no-emit-project -o /tmp/req.txt \
 && grep -vE '^(torch|nvidia-|triton|cuda-)' /tmp/req.txt > /tmp/req-cpu.txt \
 && uv pip install --python /opt/venv/bin/python -r /tmp/req-cpu.txt \
 && rm -f /tmp/req*.txt

# Bake the embedding and rerank models into the image so startup never needs the network
ARG EMBEDDING_MODEL=paraphrase-multilingual-mpnet-base-v2
ARG RERANK_MODEL=cross-encoder/mmarco-mMiniLMv2-L12-H384-v1
RUN --mount=type=cache,target=/root/.cache/hf \
    HF_HOME=/root/.cache/hf python -c "from sentence_transformers import CrossEncoder, SentenceTransformer; SentenceTransformer('${EMBEDDING_MODEL}'); CrossEncoder('${RERANK_MODEL}')" \
 && cp -r /root/.cache/hf /opt/hf
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1

COPY README.md ./
COPY src ./src
RUN uv pip install --python /opt/venv/bin/python --no-deps .

# MCP Registry ownership check: must match "name" in server.json
LABEL io.modelcontextprotocol.server.name="io.github.JoblessJoe/nubis"

# Defaults for a plain `docker run`: docs at /docs, index and logins in /state.
# A new named volume on /state inherits the owner, so www-data can write to it.
RUN mkdir -p /docs /state && chown 33:33 /state
ENV DOCS_DIR=/docs DATA_DIR=/state HOME=/state FASTMCP_HOME=/state/fastmcp

# Runs as www-data (33) so it can read Nextcloud's files (mounted read-only)
USER 33:33
EXPOSE 8000
CMD ["nubis"]
