# Solo la variante del experimento T3-14. No es una imagen de producto.
ARG BASE=kronrag:ocr-base
FROM ${BASE}
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-spa poppler-utils \
    && rm -rf /var/lib/apt/lists/*
USER 10001:10001
