FROM python:3.11-slim-bookworm

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev \
    python3-dev \
    build-essential \
 && rm -rf /var/lib/apt/lists/*

# Not root (INF26).
RUN useradd --system --uid 10001 --create-home --shell /usr/sbin/nologin app

COPY ./app /app

RUN pip3 install --no-cache-dir -r requirements.txt

EXPOSE 5000
USER app

# /health needs no token (INF21).
HEALTHCHECK --interval=30s --timeout=8s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=6).read()"

CMD ["gunicorn", "-c", "gunicorn.conf.py", "app:app"]
