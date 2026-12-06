# Trading Research Lab — FastAPI backend image
FROM python:3.11-slim

LABEL dev.cracksmity.trl="1"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UVICORN_WORKERS=1

WORKDIR /app

# Create non-root runtime user
RUN groupadd --gid 1000 trl \
    && useradd --uid 1000 --gid 1000 --shell /usr/sbin/nologin --create-home trl

COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip \
    && pip install -r /app/requirements.txt

COPY api/ /app/api/
COPY core/ /app/core/
COPY db/ /app/db/
COPY prompts/ /app/prompts/
COPY strategies/ /app/strategies/
COPY data/test_datasets/ /app/data/test_datasets/

RUN mkdir -p /app/data/db/cache /app/data/db/partitions /app/data/db/temp /app/data/results \
    && chown -R trl:trl /app

USER trl

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/status', timeout=3)"]

CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS:-1} --proxy-headers --forwarded-allow-ips='*'"]
