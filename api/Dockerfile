# The one SPOT API. Build from this folder: docker build -t spot-api api   (from the repository root)
FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# Not root (INF26): a fixed user, the same as the services it replaces.
RUN useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin app && chown app:app /app

# CPU-only PyTorch first, so that pip does not pull the default Linux wheel: that one bundles the NVIDIA CUDA
# libraries, several gigabytes the service never uses, since it runs on CPU.
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch

COPY requirements.txt requirements-image.txt ./
RUN pip install -r requirements.txt
# The photo search (SPOT_IMAGE_UPLOAD=on at run time) needs two more libraries: they are in the image only when it is built
# with --build-arg IMAGE_UPLOAD=on (the demo's). Default: off, as before.
ARG IMAGE_UPLOAD=off
RUN if [ "$IMAGE_UPLOAD" = "on" ]; then pip install -r requirements-image.txt; fi

COPY spot_api/ ./spot_api/

# The tag list, served read-only at GET /bundles.
COPY data/tagsearch/datasets/SPOT_OSM-tag-bundles.csv /app/datasets/SPOT_OSM-tag-bundles.csv
ENV BUNDLE_LIST=/app/datasets/SPOT_OSM-tag-bundles.csv

# The query's two files (the IMR schema and the opening hours function).
COPY data/query/ /app/query/
ENV SPOT_QUERY_ASSETS=/app/query

# The NLP's two files (the IMR schema and the prompt). The prompt is copied as it is: /health reports its hash.
COPY data/nlp/ /app/nlp/
ENV SPOT_NLP_ASSETS=/app/nlp

# The chat's data (the tag list and the colour table).
COPY data/chat/data/SPOT_OSM-tag-bundles.csv data/chat/data/spot_colours.csv /app/chat/data/
ENV SPOT_CHAT_ASSETS=/app/chat

EXPOSE 8080
USER app

# /live answers while the process runs; /health asks the modules' dependencies and needs no token.
HEALTHCHECK --interval=30s --timeout=8s --start-period=30s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/live' % os.environ.get('PORT', '8080'), timeout=6).read()"

# One process; no access log (the query strings carry what people search for).
CMD exec uvicorn spot_api.main:app --host 0.0.0.0 --port "${PORT:-8080}" --no-access-log
