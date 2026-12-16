ARG BASE_REGISTRY=docker.io/library
FROM ${BASE_REGISTRY}/python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MPLCONFIGDIR=/tmp/matplotlib \
    LEARNPILOT_DATA_DIR=/app/data

WORKDIR /app/backend
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources \
    && apt-get -o Acquire::Retries=3 update --error-on=any \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends fonts-noto-cjk libgomp1 tesseract-ocr tesseract-ocr-eng tesseract-ocr-chi-sim \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 learnpilot \
    && useradd --uid 10001 --gid learnpilot --no-create-home learnpilot \
    && mkdir -p /app/data \
    && chown learnpilot:learnpilot /app/data

COPY backend/requirements.txt backend/requirements.lock ./
RUN python -m pip install --no-cache-dir --requirement requirements.txt \
    && python -m pip check

COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./alembic.ini
COPY scripts/data_backup.py scripts/server_backup.py /app/scripts/

USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=20s --timeout=5s --start-period=60s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health/ready', timeout=4)"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--forwarded-allow-ips", "*", "--no-server-header", "--no-access-log", "--timeout-graceful-shutdown", "30"]
