# The SPOT loader (README.md): osm2pgsql 2.x from Debian 13 (trixie) and psql, with spot_loader.lua,
# sql/speed.sql and load.sh. The base image is pinned by digest and the package by its upstream
# version (a wildcard on the Debian revision), as in the GitHub importer's image.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0

ARG OSM2PGSQL_VERSION=2.1.1+ds-*
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && \
    apt-get install -y --no-install-recommends osm2pgsql=${OSM2PGSQL_VERSION} postgresql-client && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

COPY load.sh spot_loader.lua /loader/
COPY sql/speed.sql /loader/sql/
# No password in the image: pass PGPASSWORD (and PGHOST, PGPORT, PGUSER, PGDATABASE) at run time.
ENV PGHOST=127.0.0.1 PGPORT=5432 PGUSER=postgres PGDATABASE=osm_full
ENTRYPOINT ["/loader/load.sh"]
CMD ["load"]
