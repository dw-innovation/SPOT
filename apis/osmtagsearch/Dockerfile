FROM python:3.11-slim-bookworm

#ENV http_proxy=PROXY
#ENV https_proxy=PROXY

# No apt layer: the official Python image already ships pip, and every
# dependency installs from a prebuilt wheel.
RUN pip install --no-cache-dir --upgrade pip

# CPU-only PyTorch, installed before the requirements so that pip does not
# pull the default Linux wheel: that one bundles the NVIDIA CUDA libraries,
# several gigabytes the service never uses, since it runs on CPU.
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch torchvision

WORKDIR /app

# Not root (INF26). The home folder is the user's own: the sentence model's cache goes there when
# no model folder is mounted.
RUN useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin app

COPY --chown=app:app app /app

# The tag list, served read-only at GET /bundles (decision B); the index file is made from it.
COPY --chown=app:app datasets/SPOT_OSM-tag-bundles.csv /app/datasets/SPOT_OSM-tag-bundles.csv
ENV BUNDLE_LIST=/app/datasets/SPOT_OSM-tag-bundles.csv

COPY requirements.txt /app

RUN pip install --no-cache-dir -r /app/requirements.txt

EXPOSE 8080
USER app

# /health needs no token (INF21); the model takes a while to load.
HEALTHCHECK --interval=30s --timeout=10s --start-period=120s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT', '8080'), timeout=8).read()"

# PORT is read here (default 8080), as the README and .env.example say. No access log: its lines
# carry the query string, the searched word (decision I).
CMD exec uvicorn main:app --port "${PORT:-8080}" --host 0.0.0.0 --no-access-log
