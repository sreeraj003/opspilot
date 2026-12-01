# syntax=docker/dockerfile:1
# OpsPilot AI backend image. Contains no secrets: all configuration comes from
# environment variables supplied at runtime (see docker-compose.yml and
# docker-compose.prod.yml).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt .
# Optional build secret "build_ca": extra CA certificates (PEM) for a TLS-intercepting
# corporate proxy. It is mounted for this step only and never stored in the image.
RUN --mount=type=secret,id=build_ca,required=false \
    if [ -s /run/secrets/build_ca ]; then \
        cat /etc/ssl/certs/ca-certificates.crt /run/secrets/build_ca > /tmp/build-ca.pem \
        && export PIP_CERT=/tmp/build-ca.pem; \
    fi \
    && pip install -r requirements.txt \
    && rm -f /tmp/build-ca.pem

COPY alembic.ini .
COPY migrations ./migrations
COPY app ./app
COPY --chmod=755 docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN useradd --system --uid 10001 --no-create-home opspilot \
    && mkdir -p /app/exports /tmp/matplotlib \
    && chown opspilot /app/exports /tmp/matplotlib && chmod 700 /app/exports
# Module 16: generated export files (mount a volume here) and matplotlib's cache directory.
ENV EXPORT_STORAGE_DIR=/app/exports \
    MPLCONFIGDIR=/tmp/matplotlib
USER opspilot

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"]

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["serve"]
