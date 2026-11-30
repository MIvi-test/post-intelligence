#!/bin/sh
set -eu

if [ "$PEI_GRAFANA_DB_PASSWORD" = "$POSTGRES_PASSWORD" ]; then
    echo 'Grafana PostgreSQL bootstrap and runtime passwords must differ.' >&2
    exit 1
fi

PGHOST=/run/postgresql PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGPASSWORD="$POSTGRES_PASSWORD" \
    psql -X -w --set=ON_ERROR_STOP=1 <<'SQL'
\getenv grafana_password PEI_GRAFANA_DB_PASSWORD

BEGIN;
CREATE ROLE grafana WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOREPLICATION NOBYPASSRLS PASSWORD :'grafana_password';

REVOKE ALL ON DATABASE postgres, template0, template1, grafana FROM PUBLIC;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT CONNECT ON DATABASE grafana TO grafana;
GRANT USAGE, CREATE ON SCHEMA public TO grafana;
COMMIT;
SQL
