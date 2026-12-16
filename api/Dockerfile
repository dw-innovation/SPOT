# The one SPOT API. Build from the repository root or from api/: the context is this folder.
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# Not root (INF26): a fixed user, the same as the services it replaces.
RUN useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin app

COPY requirements.txt ./
RUN pip install -r requirements.txt

COPY spot_api/ ./spot_api/

EXPOSE 8080
USER app

# /live answers while the process runs; /health asks the modules' dependencies and needs no token.
HEALTHCHECK --interval=30s --timeout=8s --start-period=30s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/live' % os.environ.get('PORT', '8080'), timeout=6).read()"

# One process; no access log (the query strings carry what people search for).
CMD exec uvicorn spot_api.main:app --host 0.0.0.0 --port "${PORT:-8080}" --no-access-log
