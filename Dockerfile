# One image for the MCP server, the API and screens, and the evaluation (DAY5-IMPLEMENTATION.md section 1).
# Each Compose service runs a different command from it. No Node: ui/static/ is built and committed.
FROM docker.io/library/python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UCJ_EMBED_MODEL_DIR=/opt/models/all-MiniLM-L6-v2/onnx \
    UCJ_DB_PATH=/data/ucj.db \
    UCJ_CHECKPOINT_PATH=/data/checkpoints.sqlite \
    MCP_SERVER_HOST=0.0.0.0 \
    MCP_SERVER_PORT=8765

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

# The embedding model, downloaded at build time (Chroma's own download and checksum), so the first
# start doesn't need the internet for it. Then moved to a fixed path the code reads from the env.
RUN python -c "from chromadb.utils.embedding_functions.onnx_mini_lm_l6_v2 import ONNXMiniLM_L6_V2 as M; \
m = M(); m._download_model_if_not_exists(); print(m.DOWNLOAD_PATH)" \
 && mkdir -p /opt/models/all-MiniLM-L6-v2 \
 && cp -r /root/.cache/chroma/onnx_models/all-MiniLM-L6-v2/onnx /opt/models/all-MiniLM-L6-v2/ \
 && rm -rf /root/.cache/chroma

COPY . .

# Not root at run time. /data (database, checkpoints) and rag/chroma_store are volumes.
RUN useradd --create-home --uid 10001 ucj \
 && mkdir -p /data /app/rag/chroma_store \
 && chown -R ucj:ucj /data /app/rag/chroma_store \
 && chmod +x scripts/entrypoint.sh
USER ucj

EXPOSE 8000
ENTRYPOINT ["scripts/entrypoint.sh"]
CMD ["app"]
