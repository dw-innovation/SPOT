# The monitor: Python (standard library only) and Node 22 for the canary's chat path (the frontend's own code).
FROM node:22.21.1-slim AS node
FROM python:3.12-slim
COPY --from=node /usr/local/bin/node /usr/local/bin/node
WORKDIR /app
COPY bench ./bench
COPY spotbench ./spotbench
COPY e2e ./e2e
COPY benchmarking ./benchmarking
COPY baseline.json ./baseline.json
RUN useradd --create-home --uid 10001 monitor && mkdir -p /data && chown monitor /data
USER monitor
ENV LODESTAR_WORK=/data/work PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8088
HEALTHCHECK --interval=60s --timeout=5s CMD python3 -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8088/', timeout=4) else 1)" || exit 0
CMD ["./bench", "monitor"]
