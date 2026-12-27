# Bases fijadas por digest del índice, válido para amd64 y arm64. Las mismas que KronIAM.
FROM ghcr.io/astral-sh/uv:0.12.8@sha256:d1cbaeadc234fe19c0d93daabcf5e98738cd93c6d1dd4918ef6aa30735feb23a AS uv

FROM python:3.14.11-slim-trixie@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76 AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PROJECT_ENVIRONMENT=/opt/kronrag \
    UV_PYTHON=/usr/local/bin/python \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_NO_CACHE=1
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-default-groups --no-install-project
COPY . .
RUN uv sync --locked --no-default-groups --no-editable

FROM python:3.14.11-slim-trixie@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76
# En producción no se instala nada: sin pip hay menos que vigilar.
RUN python -m pip uninstall --yes --quiet --root-user-action=ignore pip \
    && groupadd --gid 10001 kronrag \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin kronrag \
    && install --directory --owner=10001 --group=10001 --mode=0700 /data \
    # Antes que los archivos: ADD daría sus permisos también a la carpeta, y nadie entraría.
    && install --directory /opt/models/multilingual-e5-small /opt/kit
COPY --from=build /opt/kronrag /opt/kronrag
# Lo que da «kronrag init». Uno a uno: en esa carpeta puede haber un .env de quien construye.
COPY --chmod=0444 compose.yaml docs/agente.md deploy/local/.gitignore deploy/local/kronrag.ps1 \
    deploy/local/kronrag.sh deploy/local/preparar.py /opt/kit/
# El modelo de embeddings incluido, con su huella: kronrag/providers/local.py la vuelve a comprobar.
ADD --chmod=0444 --checksum=sha256:dd476dd0c2514e9b9be83aeb3853fac0763e0bdf4a71645407587d77c48a2d88 \
    https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/model_qint8_avx512_vnni.onnx \
    /opt/models/multilingual-e5-small/model.onnx
ADD --chmod=0444 --checksum=sha256:0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39 \
    https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3/onnx/tokenizer.json \
    /opt/models/multilingual-e5-small/tokenizer.json
ENV PATH=/opt/kronrag/bin:/usr/local/bin:/usr/bin:/bin \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    KRONRAG_HOST=0.0.0.0 \
    KRONRAG_DATA_DIR=/data \
    KRONRAG_MODELS_DIR=/opt/models \
    ORT_DISABLE_TELEMETRY=1
ARG VERSION=unknown
ARG REVISION=unknown
LABEL org.opencontainers.image.title="KronRAG by BLANDSKRON" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.description="Conocimiento y recuperación para aplicaciones y agentes, autohospedable" \
      org.opencontainers.image.vendor="BLANDSKRON" \
      org.opencontainers.image.source="https://github.com/Blandskron/KronRAG" \
      org.opencontainers.image.version="$VERSION" \
      org.opencontainers.image.revision="$REVISION"
USER 10001:10001
VOLUME /data
EXPOSE 8060
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --start-interval=1s \
    CMD ["kronrag", "healthcheck"]
ENTRYPOINT ["kronrag"]
CMD ["serve"]
