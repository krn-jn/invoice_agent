# Stdlib-only service - small, fast-building image, nothing to compile.
FROM python:3.12-slim

WORKDIR /app

# No third-party packages today; this line becomes meaningful the moment
# you add any (e.g. a real OpenAI SDK) without touching the rest of the file.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Persisted task/idempotency/decision store lives here. Render's local disk
# is ephemeral across deploys/restarts unless you attach a Render Disk
# mounted at this path - see README for details.
ENV DATA_DIR=/app/data
RUN mkdir -p ${DATA_DIR}

# Render injects PORT at runtime; 8080 is just the local default.
ENV PORT=8080
EXPOSE 8080

# Run as a non-root user.
RUN useradd --create-home appuser && chown -R appuser:appuser /app
USER appuser

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s \
  CMD python -c "import urllib.request,os,sys; \
    urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8080\")}/.well-known/agent-card.json', timeout=3)" || exit 1

CMD ["python", "-m", "app.server"]
