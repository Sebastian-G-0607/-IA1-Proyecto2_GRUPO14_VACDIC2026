FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=America/Guatemala \
    PYTHONPATH=/app/src

WORKDIR /app

COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt

COPY src ./src
COPY tests ./tests

RUN useradd --create-home --shell /usr/sbin/nologin robotin \
    && chown -R robotin:robotin /app

USER robotin

EXPOSE 8005

CMD ["python", "-m", "citas_mcp.app"]
