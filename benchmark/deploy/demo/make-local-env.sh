#!/usr/bin/env bash
# Writes .env (and ../monitor/monitor.env) for the LOCAL test: random internal secrets, the hub settings read from the chat
# repository's .env (never printed), test names. For the server the secrets are generated there (../README.md).
#   make-local-env.sh [path of the chat's .env]
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CHAT_ENV="${1:-$HERE/../../../../Spot-Chatbot/.env}"
umask 077
rnd() { openssl rand -hex 24; }
get() { grep -E "^$1=" "$CHAT_ENV" | head -1 | cut -d= -f2- | sed -e 's/^"//' -e 's/"$//' -e "s/^'//" -e "s/'\$//"; }
cat > "$HERE/.env" <<EOT
DEMO_DOMAIN=spot.test.local
FRONT_NETWORK=spot-front-test
PG_PASSWORD=$(rnd)
ES_PASSWORD=$(rnd)
SERVICE_TOKEN_SECRET=$(rnd)
NEXTAUTH_SECRET=$(rnd)
APP_SALT=$(rnd)
HEALTH_TOKEN=$(rnd)
ANALYTICS_INTERNAL_AUTH=analytics:$(rnd)
LLM_BASE_URL=$(get LLM_BASE_URL)
LLM_API_KEY=$(get LLM_API_KEY)
LLM_MODEL=$(get LLM_MODEL)
NLP_LLM_MODEL=GPT-oss-120b
NEXTAUTH_URL=http://spot.test.local
MAIL_ACCOUNT=no-reply@spot.test.local
MAIL_IMAP=
MAIL_PORT=465
MAIL_USERNAME=
MAIL_PASSWORD=
EMAIL_ALLOWED_DOMAINS=*
LOG_DISK_LIMIT=1GB
ES_HEAP=512m
QUERY_WORKERS=2
ANALYTICS_DB=SPOTDemoAnalytics
EOT
cp -n "$HERE/../monitor/monitor.env.example" "$HERE/../monitor/monitor.env"
sed -i -e "s#^MONITOR_DASHBOARD_PASSWORD=.*#MONITOR_DASHBOARD_PASSWORD=$(rnd)#" \
       -e "s#^MONITOR_FRONTEND_HEALTH_TOKEN=.*#MONITOR_FRONTEND_HEALTH_TOKEN=$(grep ^HEALTH_TOKEN= "$HERE/.env" | cut -d= -f2)#" "$HERE/../monitor/monitor.env"
echo "[make-local-env] wrote .env and ../monitor/monitor.env (secrets not shown)" >&2
