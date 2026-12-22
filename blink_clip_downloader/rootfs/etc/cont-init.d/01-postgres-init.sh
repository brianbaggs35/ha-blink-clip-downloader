#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
# ==============================================================================
# One-shot PostgreSQL 17 data directory bootstrap.
#
# cont-init.d scripts run once, sequentially, before any s6-rc service that
# depends on "base" starts, so the data directory is ready by the time
# s6-rc.d/postgresql (the actual long-running, s6-supervised server process)
# starts. The "blink" role and "blink_clips" database are made later, by
# /usr/bin/blink-db-ensure, against the running server and on every start.
#
# The data directory lives under /data so it survives add-on
# updates/restarts the same way clip files and the old SQLite file always
# did — everything else in this container's filesystem is recreated fresh
# from the image on every start.
# ==============================================================================
set -e

PGDATA=/data/postgresql/17/main
PG_BIN=/usr/lib/postgresql/17/bin
SOCKET_DIR=/var/run/postgresql

mkdir -p /data/postgresql "${SOCKET_DIR}"
chown postgres:postgres /data/postgresql "${SOCKET_DIR}"

# An existing cluster — i.e. every upgrade — was written by whatever uid the
# `postgres` user happened to get when *that* version's image was built.
# That uid is allocated at build time from whatever is free, and the base
# image is pinned by tag rather than digest, so an upstream rebuild that
# adds a system user can shift it. postgres refuses outright to start on a
# data directory it does not own ("data directory has wrong ownership"), and
# because s6-rc.d/blink-downloader/run waits on pg_isready forever, the
# add-on would hang with no web UI at all to diagnose it through — the worst
# possible failure mode for someone who just pressed Update. Repairing the
# ownership here costs one stat on every start and removes the whole class.
if [ -s "${PGDATA}/PG_VERSION" ] && [ "$(stat -c '%U' "${PGDATA}")" != "postgres" ]; then
  bashio::log.warning "PostgreSQL data directory ${PGDATA} is owned by $(stat -c '%U:%G' "${PGDATA}") rather than postgres:postgres — repairing so the existing database can be opened."
  chown -R postgres:postgres "${PGDATA}"
fi

if [ ! -s "${PGDATA}/PG_VERSION" ]; then
  bashio::log.info "Initializing PostgreSQL 17 data directory at ${PGDATA}..."
  # Built next to its final place and renamed into it only once complete, so
  # a first start that is interrupted leaves nothing that looks like a
  # database: the next one discards the leftover and starts over.
  STAGING="${PGDATA}.initializing"
  rm -rf "${STAGING}"
  mkdir -p "${STAGING}"
  chown postgres:postgres "${STAGING}"

  su -s /bin/bash postgres -c "${PG_BIN}/initdb -D ${STAGING} --auth-local=trust --auth-host=reject --no-instructions"

  # Local Unix-socket-only, trust-authenticated — the only thing that can
  # ever reach this server is another process inside this same container.
  # This is the same trust boundary the previous SQLite file relied on
  # (filesystem permissions, no in-band auth), not a weaker one.
  echo "local all all trust" > "${STAGING}/pg_hba.conf"
  sync
  # -T: replaces an empty directory in the way, and fails on a non-empty one
  # rather than moving the new cluster inside it.
  mv -T "${STAGING}" "${PGDATA}"
  bashio::log.info "PostgreSQL data directory ready."
fi

# No TCP listener. Checked on every start rather than written once, so a
# cluster whose first start was cut short before this was written gets it.
if ! grep -q "^listen_addresses = ''" "${PGDATA}/postgresql.conf"; then
  {
    echo "listen_addresses = ''"
    echo "unix_socket_directories = '${SOCKET_DIR}'"
  } >> "${PGDATA}/postgresql.conf"
fi
