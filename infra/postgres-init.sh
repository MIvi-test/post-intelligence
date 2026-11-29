#!/bin/sh
set -eu

if [ "$PEI_POSTGRES_USER" = "$POSTGRES_USER" ] || [ "$PEI_POSTGRES_PASSWORD" = "$POSTGRES_PASSWORD" ]; then
    echo 'PostgreSQL bootstrap and runtime credentials must use different usernames and passwords.' >&2
    exit 1
fi

PGHOST=/run/postgresql PGUSER="$POSTGRES_USER" PGDATABASE="$POSTGRES_DB" PGPASSWORD="$POSTGRES_PASSWORD" \
    psql -X -w --set=ON_ERROR_STOP=1 <<'SQL'
\getenv app_user PEI_POSTGRES_USER
\getenv app_password PEI_POSTGRES_PASSWORD
\getenv app_db POSTGRES_DB

BEGIN;
CREATE ROLE :"app_user" WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOREPLICATION NOBYPASSRLS PASSWORD :'app_password';

REVOKE ALL ON DATABASE postgres, template0, template1 FROM PUBLIC;
REVOKE ALL ON DATABASE :"app_db" FROM PUBLIC;
GRANT CONNECT, CREATE ON DATABASE :"app_db" TO :"app_user";
COMMIT;
SQL
