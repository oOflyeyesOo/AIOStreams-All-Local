#!/bin/sh
set -eu

echo "[init-postgres] Waiting for shared-postgres to be fully ready to accept queries..."
max_retries=${DB_WAIT_RETRIES:-60}
count=0

until pg_isready -h shared-postgres -U postgres -d postgres >/dev/null 2>&1 && psql -h shared-postgres -U postgres -d postgres -c "SELECT 1;" >/dev/null 2>&1; do
  count=$((count + 1))
  if [ $count -ge $max_retries ]; then
    echo "[init-postgres] ERROR: Timed out waiting for shared-postgres after ${max_retries} attempts." >&2
    exit 1
  fi
  sleep 1
done

echo "[init-postgres] shared-postgres is ready! Verifying and provisioning application databases..."

for db in zilean aiometadata; do
  echo "[init-postgres] Checking database '$db'..."
  exists=$(psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname = '$db';")
  if [ "$exists" != "1" ]; then
    echo "[init-postgres] Creating database '$db'..."
    psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "CREATE DATABASE $db;"
    echo "[init-postgres] ✓ Database '$db' created."
  else
    echo "[init-postgres] ✓ Database '$db' already exists."
  fi
done

provision_app_role() {
  db="$1"
  role="$2"
  pw="$3"
  [ -n "$pw" ] || return 0
  case "$role" in
    *[!a-z0-9_]*|"")
      echo "[init-postgres] ERROR: Invalid role name '$role' for database '$db'." >&2
      exit 1
      ;;
  esac
  echo "[init-postgres] Provisioning non-superuser role '$role' for database '$db'..."
  ROLE_NAME="$role" ROLE_PW="$pw" DB_NAME="$db" psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres <<'SQL'
\getenv role_name ROLE_NAME
\getenv role_pw ROLE_PW
\getenv db_name DB_NAME
SELECT format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD %L', :'role_name', :'role_pw')
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'role_name')\gexec
SELECT format('ALTER ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD %L', :'role_name', :'role_pw')\gexec
SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', :'db_name')\gexec
SELECT format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO %I', :'db_name', :'role_name')\gexec
SQL
  ROLE_NAME="$role" DB_NAME="$db" psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d "$db" <<'SQL'
\getenv role_name ROLE_NAME
SELECT format('GRANT USAGE, CREATE ON SCHEMA public TO %I', :'role_name')\gexec
SELECT format('GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA public TO %I', :'role_name')\gexec
SELECT format('GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA public TO %I', :'role_name')\gexec
SELECT format('GRANT ALL PRIVILEGES ON ALL FUNCTIONS IN SCHEMA public TO %I', :'role_name')\gexec
SELECT format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL PRIVILEGES ON TABLES TO %I', :'role_name')\gexec
SELECT format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL PRIVILEGES ON SEQUENCES TO %I', :'role_name')\gexec
SELECT format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL PRIVILEGES ON FUNCTIONS TO %I', :'role_name')\gexec
SQL
  echo "[init-postgres] ✓ Role '$role' ready for database '$db'."
}

provision_app_role "zilean" "${ZILEAN_DB_USER:-zilean}" "${ZILEAN_DB_PASSWORD:-}"
provision_app_role "aiometadata" "${AIOMETADATA_DB_USER:-aiometadata}" "${AIOMETADATA_DB_PASSWORD:-}"

echo "[init-postgres] Applying PostgreSQL autovacuum and durability-preserving performance settings..."
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "ALTER SYSTEM SET synchronous_commit = 'on';" 2>/dev/null || true
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "ALTER SYSTEM SET autovacuum_vacuum_scale_factor = '0.05';" 2>/dev/null || true
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "ALTER SYSTEM SET autovacuum_vacuum_cost_limit = '200';" 2>/dev/null || true
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "ALTER SYSTEM SET checkpoint_completion_target = '0.9';" 2>/dev/null || true
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "ALTER SYSTEM SET maintenance_work_mem = '128MB';" 2>/dev/null || true
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "ALTER SYSTEM SET work_mem = '32MB';" 2>/dev/null || true
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "ALTER SYSTEM SET shared_buffers = '256MB';" 2>/dev/null || true
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "ALTER SYSTEM SET effective_cache_size = '512MB';" 2>/dev/null || true
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "ALTER SYSTEM SET max_connections = '50';" 2>/dev/null || true
psql -v ON_ERROR_STOP=1 -h shared-postgres -U postgres -d postgres -c "SELECT pg_reload_conf();" 2>/dev/null || true

echo "[init-postgres] All application databases successfully verified and ready!"
exit 0
