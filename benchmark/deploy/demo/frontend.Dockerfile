# The frontend as a production build (next build, standalone) for the demo. Build context: the frontend checkout
# (compose.yaml sets it; `frontend.Dockerfile.dockerignore` leaves out node_modules, .next and .git).
# The NEXT_PUBLIC_* values are baked in at build time; none of them names a domain: the map's tiles are fetched
# from the same origin and the server's own address is the loopback one.
FROM node:22.21.1-slim AS build
ENV NEXT_TELEMETRY_DISABLED=1 NEXT_OUTPUT=standalone COREPACK_ENABLE_DOWNLOAD_PROMPT=0
RUN corepack enable
WORKDIR /src
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY . .
ARG NEXT_PUBLIC_PMTILES_URL=/tiles/demo.pmtiles
ARG NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:3000
# DF5: the frontend's only use of this value hides the header's "Query" button (the query editor) when it is
# "production"; the demo shows the editor, so it is built as "demo". Nothing else reads it.
ARG NEXT_PUBLIC_ENVIRONMENT=demo
ARG NEXT_PUBLIC_VERSION=demo
ARG NEXT_PUBLIC_PROTOMAPS_FLAVOR=light
ARG NEXT_PUBLIC_PROTOMAPS_LANG=en
ARG NEXT_PUBLIC_REPORT_URL=
ARG NEXT_PUBLIC_SITE_URL=
ENV NEXT_PUBLIC_PMTILES_URL=$NEXT_PUBLIC_PMTILES_URL NEXT_PUBLIC_API_BASE_URL=$NEXT_PUBLIC_API_BASE_URL \
    NEXT_PUBLIC_ENVIRONMENT=$NEXT_PUBLIC_ENVIRONMENT NEXT_PUBLIC_VERSION=$NEXT_PUBLIC_VERSION \
    NEXT_PUBLIC_PROTOMAPS_FLAVOR=$NEXT_PUBLIC_PROTOMAPS_FLAVOR NEXT_PUBLIC_PROTOMAPS_LANG=$NEXT_PUBLIC_PROTOMAPS_LANG \
    NEXT_PUBLIC_REPORT_URL=$NEXT_PUBLIC_REPORT_URL NEXT_PUBLIC_SITE_URL=$NEXT_PUBLIC_SITE_URL
# The address of the one API, fixed at build time (the rewrite of /api/* in next.config.js is made by `next build`): every /api/* path
# but next-auth's /api/auth/* goes to it. The API is the service `api` of the demo's compose.
ARG SPOT_API_URL=http://api:8080
ENV SPOT_API_URL=$SPOT_API_URL
RUN pnpm build

FROM node:22.21.1-slim
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
WORKDIR /app
COPY --from=build /src/.next/standalone ./
COPY --from=build /src/.next/static ./.next/static
COPY --from=build /src/public ./public
RUN useradd --create-home --uid 10002 spot
USER spot
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s CMD node -e "fetch('http://127.0.0.1:3000/api/health').then(r=>process.exit(r.status<500?0:1)).catch(()=>process.exit(1))"
CMD ["node", "server.js"]
