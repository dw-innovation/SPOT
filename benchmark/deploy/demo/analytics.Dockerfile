# The analytics dashboard (kid2-spot-analytics) as a standalone production build under a base path. Build context: the
# analytics checkout (compose.yaml sets it). The base path is a build-time setting (ANALYTICS_BASE_PATH).
FROM node:22.21.1-slim AS build
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_OUTPUT=standalone COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable && corepack prepare pnpm@10.34.5 --activate
WORKDIR /src
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile
COPY . .
ARG ANALYTICS_BASE_PATH=/analytics
# the link of the Status tab: the status page is the root of the same address
ARG NEXT_PUBLIC_STATUS_URL=/
ENV ANALYTICS_BASE_PATH=$ANALYTICS_BASE_PATH NEXT_PUBLIC_STATUS_URL=$NEXT_PUBLIC_STATUS_URL
RUN pnpm build

FROM node:22.21.1-slim
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=8080 HOSTNAME=0.0.0.0
WORKDIR /app
COPY --from=build /src/.next/standalone ./
COPY --from=build /src/.next/static ./.next/static
COPY --from=build /src/public ./public
# the demo data generator (node demo/demoData.mjs generate | remove | status); it needs the mongodb package the app has
COPY --from=build /src/demo ./demo
RUN useradd --create-home --uid 10003 spot
USER spot
EXPOSE 8080
CMD ["node", "server.js"]
