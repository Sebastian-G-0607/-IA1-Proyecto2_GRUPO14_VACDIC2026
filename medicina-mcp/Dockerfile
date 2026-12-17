FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SWI_HOME_DIR=/usr/lib/swi-prolog \
    PORT=8001 \
    HOST=0.0.0.0

RUN apt-get update && apt-get install -y --no-install-recommends \
    swi-prolog-nox \
    gcc \
    libc6-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PROLOG_MAIN_PATH=/app/prolog/main.pl

COPY pyproject.toml ./
COPY prolog ./prolog
COPY src ./src

RUN pip install --no-cache-dir . \
    && apt-get purge -y --auto-remove gcc libc6-dev pkg-config \
    && rm -rf /var/lib/apt/lists/*

EXPOSE 8001

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/health')" || exit 1

CMD ["python", "-m", "medicina_mcp"]
