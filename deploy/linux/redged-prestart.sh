#!/bin/sh
# Executado antes do gunicorn: migracoes e integracao Oracle (mesma logica do docker/entrypoint.sh).
set -e
cd /opt/redged/backend
PY=/opt/redged/venv/bin/python

mkdir -p "${REDGED_MEDIA_ROOT:-/var/lib/redged/media}"
"$PY" manage.py migrate --noinput

if grep -qE '^ORACLE_ENABLED=1' .env 2>/dev/null; then
  "$PY" manage.py redged_set_integration --from-env \
    || echo "WARN: integracao Oracle (--from-env) nao aplicada; verifique REDGED_CONFIG_KEY e ORACLE_*"
fi
