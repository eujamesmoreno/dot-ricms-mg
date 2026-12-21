FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=America/Sao_Paulo \
    RICMS_PROJECT_DIR=/app \
    RICMS_OUTPUT_DIR=/app/output \
    RICMS_DB_PATH=/app/data/ricms_state.db \
    RICMS_LOG_DIR=/app/logs

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    tzdata \
    libatomic1 \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime \
    && echo $TZ > /etc/timezone \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && playwright install --with-deps chromium

COPY config.py ./
COPY src ./src

RUN mkdir -p /app/data /app/logs /app/output

HEALTHCHECK --interval=60s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import config; assert config.DB_PATH.parent.exists() and config.LOG_DIR.exists()"

CMD ["python", "-u", "-m", "src.scheduler"]
