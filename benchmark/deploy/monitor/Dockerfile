# The monitor for the demo (spot-monitor): Python 3.12 (the monitor itself uses the standard library; pymongo reads the
# weekly counts of refusals), Node 22 and the pieces of the frontend's source the canary's chat path runs (its own
# conversion code: src/ and three packages). Build from the repository root with the frontend as a named context:
#   docker build -f deploy/monitor/Dockerfile --build-context frontend=../kid2-spot-frontend .
FROM node:22.21.1-slim AS packages
WORKDIR /pkg
COPY --from=frontend package.json /frontend-package.json
# the versions the frontend pins (typescript for the loader, lodash and pluralize for the chat code)
RUN set -e; ts=$(node -p "require('/frontend-package.json').devDependencies.typescript.replace(/^[^0-9]*/,'')"); \
    lodash=$(node -p "require('/frontend-package.json').dependencies.lodash.replace(/^[^0-9]*/,'')"); \
    pluralize=$(node -p "require('/frontend-package.json').dependencies.pluralize.replace(/^[^0-9]*/,'')"); \
    npm init -y >/dev/null && npm install --no-audit --no-fund typescript@$ts lodash@$lodash pluralize@$pluralize

FROM node:22.21.1-slim AS node
FROM python:3.12-slim
COPY --from=node /usr/local/bin/node /usr/local/bin/node
RUN pip install --no-cache-dir pymongo==4.10.1
WORKDIR /app
COPY bench ./bench
COPY spotbench ./spotbench
COPY e2e ./e2e
COPY benchmarking ./benchmarking
COPY baseline.json ./baseline.json
COPY --from=frontend package.json /frontend/package.json
COPY --from=frontend src /frontend/src
COPY --from=packages /pkg/node_modules /frontend/node_modules
RUN useradd --create-home --uid 10001 monitor && mkdir -p /data && chown monitor /data
USER monitor
ENV LODESTAR_WORK=/data/work PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MONITOR_NODE=node MONITOR_FRONTEND_CHECKOUT=/frontend
EXPOSE 8088
# healthy while the dashboard answers at all: 200, 401 (a password is asked) or 503 (closed, or no check yet)
HEALTHCHECK --interval=60s --timeout=5s CMD python3 -c "import os,sys,urllib.request as r; exec('try:\n r.urlopen(\'http://127.0.0.1:%s/\' % os.getenv(\'MONITOR_DASHBOARD_PORT\', \'8088\'), timeout=4)\nexcept r.HTTPError as x:\n sys.exit(0 if x.code in (401, 503) else 1)\nexcept Exception:\n sys.exit(1)')"
CMD ["./bench", "monitor"]
