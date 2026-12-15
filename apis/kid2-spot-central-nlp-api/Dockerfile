FROM python:3.12-slim-bookworm

# ENV http_proxy=ADD_PROXY
# ENV https_proxy=ADD_PROXY

# No apt layer: the official Python image already ships pip, and nothing
# else here needs a system package.
RUN pip install --no-cache-dir --upgrade pip

WORKDIR /app

# Not root (INF26): a fixed user; /app is its own, because the service writes its log file there.
RUN useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin app && chown app:app /app

COPY --chown=app:app app /app
COPY --chown=app:app data /app/data

COPY requirements.txt /app

RUN pip install --no-cache-dir -r /app/requirements.txt

EXPOSE 8080
USER app

# /health needs no token (INF21); the container is marked unhealthy when the service stops answering.
HEALTHCHECK --interval=30s --timeout=8s --start-period=30s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=6).read()"

# No --reload: it watches the code for changes, which production never needs (NLP26).
CMD exec uvicorn main:app --port 8080 --host 0.0.0.0
