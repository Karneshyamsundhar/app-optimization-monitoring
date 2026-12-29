#!/bin/sh
# Starts PostgreSQL, Redis and the API in one container, with fresh sample data each time.
set -e
PATH="$(ls -d /usr/lib/postgresql/*/bin):$PATH"
export PGDATA=/tmp/postgres
rm -rf "$PGDATA"
initdb --username=store --auth=trust --no-sync >/dev/null
pg_ctl start --wait --log=/tmp/postgres.log --options="-c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp -c shared_buffers=48MB -c max_connections=30 -c fsync=off"
createdb --host=127.0.0.1 --username=store store
redis-server --bind 127.0.0.1 --save "" --maxmemory 32mb --maxmemory-policy allkeys-lru --daemonize yes >/dev/null
export DATABASE_URL=postgresql://store@127.0.0.1:5432/store REDIS_URL=redis://127.0.0.1:6379/0 DB_POOL_SIZE=5
python -m db.setup --orders 20000
exec uvicorn demo.main:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}" --no-access-log --timeout-keep-alive 120
