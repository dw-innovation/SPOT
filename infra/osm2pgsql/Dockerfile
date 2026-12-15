# osm2pgsql 2.x from Debian 13 (trixie). The base image is pinned by digest. The package is pinned to
# the upstream version with a wildcard on the Debian revision, so a point update of Debian (a new
# "+ds-2") still installs; a new upstream version needs the change below (apt-cache policy osm2pgsql).
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0

ARG OSM2PGSQL_VERSION=2.1.1+ds-*
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && \
    apt-get install -y --no-install-recommends osm2pgsql=${OSM2PGSQL_VERSION} postgresql-client && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# The import script, its allow list and the SQL to run after the import. Mount a folder over
# /data to use another script or list, or to give the extract (the default PBF_PATH).
COPY data/filter.lua data/allowed_tags.txt /data/
COPY sql/planet.sql sql/speed.sql /sql/
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

# Settings of the default command (see docker-entrypoint.sh). There is no default password:
# pass PGPASSWORD at run time.
ENV PBF_PATH=/data/data.osm.pbf \
    LUA_SCRIPT_PATH=/data/filter.lua \
    PLANET_SQL=/sql/planet.sql \
    SPEED_SQL=/sql/speed.sql \
    OSM2PGSQL_PROCESSES=1 \
    PGHOST=host.docker.internal \
    PGPORT=5432 \
    PGUSER=postgres \
    PGDATABASE=osm_db

ENTRYPOINT ["docker-entrypoint.sh"]
