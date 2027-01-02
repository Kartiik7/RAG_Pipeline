ARG PYTHON_IMAGE=python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e

FROM ${PYTHON_IMAGE} AS uv-base
RUN pip install --no-cache-dir --disable-pip-version-check uv==0.13.0
WORKDIR /app
COPY pyproject.toml uv.lock ./

FROM uv-base AS api-builder
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
RUN uv sync --locked --no-dev --no-install-project --compile-bytecode
COPY src ./src
COPY scripts ./scripts
RUN EMBEDDING_MODEL=${EMBEDDING_MODEL} /opt/venv/bin/python scripts/download_embedding_model.py /opt/models/embedding
RUN /opt/venv/bin/python scripts/download_reranker_model.py /opt/models/reranker

FROM uv-base AS worker-builder
ARG EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
ENV UV_PROJECT_ENVIRONMENT=/opt/venv
ENV PYTHONPATH=/app/src
RUN uv sync --locked --no-dev --group worker --no-install-project --compile-bytecode
COPY src ./src
COPY scripts ./scripts
RUN EMBEDDING_MODEL=${EMBEDDING_MODEL} /opt/venv/bin/python scripts/download_ingestion_models.py

FROM ${PYTHON_IMAGE} AS runtime-base
ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --create-home app \
    && mkdir -p /home/app/blobs /tmp/rag-ingestion \
    && chown app:app /home/app/blobs /tmp/rag-ingestion
USER app:app

FROM runtime-base AS api
ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    PYTHONPATH=/app/src \
    BLOB_LOCAL_ROOT=/home/app/blobs \
    EMBEDDING_MODEL_PATH=/opt/models/embedding \
    RERANKER_MODEL_PATH=/opt/models/reranker
COPY --from=api-builder /opt/venv /opt/venv
COPY --from=api-builder /app/src ./src
COPY --from=api-builder --chown=root:root /opt/models /opt/models
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD ["python", "-c", "from urllib.request import urlopen; response = urlopen('http://127.0.0.1:8000/api/livez', timeout=2); raise SystemExit(0 if response.status == 200 else 1)"]
CMD ["uvicorn", "--factory", "--app-dir", "/app/src", "rag_platform.main:create_default_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

FROM runtime-base AS worker
ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    PYTHONPATH=/app/src \
    DOCLING_ARTIFACTS_PATH=/opt/models/docling \
    CHUNK_TOKENIZER_PATH=/opt/models/tokenizer \
    EMBEDDING_MODEL_PATH=/opt/models/embedding \
    TMP=/tmp/rag-ingestion \
    TEMP=/tmp/rag-ingestion
COPY --from=worker-builder /opt/venv /opt/venv
COPY --from=worker-builder /app/src ./src
COPY --from=worker-builder --chown=root:root /opt/models /opt/models
CMD ["python", "-m", "rag_platform.worker"]
