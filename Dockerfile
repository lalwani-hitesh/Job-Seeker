# Standard library only -> no pip install step, tiny attack surface.
FROM python:3.12-slim

# Run as an unprivileged user; /data holds the SQLite file (mount a volume there).
RUN useradd --system --uid 10001 --home /app broker && mkdir /data && chown broker /data
WORKDIR /app
COPY jobbroker/ jobbroker/
COPY data/ data/

USER broker
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    BROKER_DB=/data/broker.db LOG_FORMAT=json
VOLUME /data
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"

# Bind to all interfaces inside the container; publish the port to localhost only
# (see docker-compose.yml). There is no authentication - see docs/DEPLOYMENT.md.
CMD ["python", "-m", "jobbroker", "serve", "--host", "0.0.0.0", "--port", "8080"]
