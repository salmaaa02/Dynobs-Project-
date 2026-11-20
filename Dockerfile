FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# Non-root user. /targets (file_sd output) and /data (inventory, event log) are created
# here so that named volumes mounted over them inherit this ownership on first use.
RUN useradd --uid 10001 --create-home app \
    && mkdir -p /targets /data \
    && chown app:app /targets /data

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

# Seed data for the demo (mock connector). Ignored when a real connector is configured.
COPY --chown=app:app deploy/demo/inventory.json /data/inventory.json

USER app
EXPOSE 9876
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9876/healthz', timeout=3)"

ENTRYPOINT ["dynobs"]
CMD ["run", "-c", "/etc/dynobs/dynobs.demo.toml"]
