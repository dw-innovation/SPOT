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
# healthy while the dashboard answers at all: 200, 401 (a password is asked) or 503 (closed, or no check yet)
HEALTHCHECK --interval=60s --timeout=5s CMD python3 -c "import os,sys,urllib.request as r; exec('try:\n r.urlopen(\'http://127.0.0.1:%s/\' % os.getenv(\'MONITOR_DASHBOARD_PORT\', \'8088\'), timeout=4)\nexcept r.HTTPError as x:\n sys.exit(0 if x.code in (401, 503) else 1)\nexcept Exception:\n sys.exit(1)')"
CMD ["./bench", "monitor"]
