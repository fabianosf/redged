#!/usr/bin/env bash
# Instala/atualiza o RedGED como servico do Linux (sem Docker).
# Uso: sudo ./deploy/linux/install-linux-service.sh [opcoes]
#
#   --source DIR        pasta com backend/, docs/, agent/, frontend/dist/ (padrao: raiz deste repositorio)
#   --oracle-ic DIR     Instant Client Oracle a copiar para /opt/oracle/instantclient
#   --skip-packages     nao roda apt (atualizacoes)
#   --activate          habilita nginx (porta 8080) + redged no boot e inicia ambos
#   --restart           reinicia o servico ao final (atualizacoes)
#
# Idempotente: pode ser repetido. Nao sobrescreve /opt/redged/backend/.env existente.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ORACLE_IC=""
SKIP_PACKAGES=0
ACTIVATE=0
RESTART=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --source) SRC="$(cd "$2" && pwd)"; shift 2 ;;
    --oracle-ic) ORACLE_IC="$2"; shift 2 ;;
    --skip-packages) SKIP_PACKAGES=1; shift ;;
    --activate) ACTIVATE=1; shift ;;
    --restart) RESTART=1; shift ;;
    *) echo "Argumento desconhecido: $1" >&2; exit 2 ;;
  esac
done

[[ $EUID -eq 0 ]] || { echo "Execute como root: sudo $0" >&2; exit 1; }
command -v apt-get >/dev/null || { echo "Suporta apenas Debian/Ubuntu (apt)." >&2; exit 1; }
for item in backend/requirements.txt backend/manage.py frontend/dist/index.html deploy/linux/redged.service; do
  [[ -e "$SRC/$item" ]] || { echo "Faltando $SRC/$item" >&2; exit 1; }
done

APP=/opt/redged
DATA=/var/lib/redged
LOGS=/var/log/redged
log() { printf '\n== %s\n' "$*"; }

if [[ $SKIP_PACKAGES -eq 0 ]]; then
  log "Pacotes do sistema"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  LIBAIO=libaio1; apt-cache show libaio1t64 >/dev/null 2>&1 && LIBAIO=libaio1t64
  apt-get install -y -qq --no-install-recommends \
    python3 python3-venv python3-dev nginx rsync sane-utils sane-airscan \
    tesseract-ocr tesseract-ocr-por tesseract-ocr-eng libzbar0 "$LIBAIO" img2pdf \
    default-libmysqlclient-dev build-essential pkg-config
  # Ubuntu 24.04: o Oracle Client procura libaio.so.1 (o pacote traz libaio.so.1t64)
  if ! ldconfig -p | grep -q 'libaio\.so\.1 '; then
    lib="$(ls /usr/lib/x86_64-linux-gnu/libaio.so.1t64 2>/dev/null || true)"
    [[ -n "$lib" ]] && ln -sf "$lib" /usr/lib/x86_64-linux-gnu/libaio.so.1 && ldconfig
  fi
  # O nginx sobe sozinho no apt; so deve rodar depois do --activate (porta 8080 pode estar ocupada).
  systemctl stop nginx 2>/dev/null || true
  systemctl disable nginx 2>/dev/null || true
  rm -f /etc/nginx/sites-enabled/default
fi

log "Usuario e pastas"
id redged >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin redged
for group in scanner lp; do getent group "$group" >/dev/null && usermod -aG "$group" redged || true; done
mkdir -p "$APP" "$DATA/media" "$LOGS"

log "Copiando aplicacao para $APP"
if [[ "$SRC" == "$APP" ]]; then
  echo "  origem = destino; nada a copiar"
else
rsync -a --delete \
  --exclude '.venv' --exclude '.winvenv' --exclude '__pycache__' --exclude '*.pyc' \
  --exclude 'db.sqlite3' --exclude 'media' --exclude '.env' --exclude '.env.*' \
  --exclude '_backup_pre_db_redged' --exclude '.pytest_cache' --exclude 'import_ged_log.txt' \
  "$SRC/backend/" "$APP/backend/"
mkdir -p "$APP/frontend" "$APP/docs" "$APP/agent" "$APP/deploy"
rsync -a --delete "$SRC/frontend/dist/" "$APP/frontend/dist/"
[[ -d "$SRC/docs" ]] && rsync -a --delete "$SRC/docs/" "$APP/docs/"
[[ -d "$SRC/agent" ]] && rsync -a --delete --exclude 'build' --exclude '__pycache__' "$SRC/agent/" "$APP/agent/"
rsync -a --delete "$SRC/deploy/" "$APP/deploy/"
fi
sed -i 's/\r$//' "$APP"/deploy/linux/*.sh "$APP"/deploy/linux/redged.init "$APP"/deploy/linux/redged.service \
  "$APP"/deploy/linux/redged.nginx.conf "$APP"/deploy/linux/redged.logrotate "$APP"/agent/*.sh 2>/dev/null || true
chmod +x "$APP"/deploy/linux/*.sh

if [[ ! -f "$APP/backend/.env" ]]; then
  if [[ -f "$SRC/backend/.env" ]]; then
    install -m 600 "$SRC/backend/.env" "$APP/backend/.env"
    echo "  .env copiado de $SRC/backend/.env"
  else
    echo "AVISO: $APP/backend/.env nao existe; crie a partir de backend/.env.example." >&2
  fi
fi
chmod 600 "$APP/backend/.env" 2>/dev/null || true

if [[ -n "$ORACLE_IC" ]]; then
  log "Oracle Instant Client -> /opt/oracle/instantclient"
  mkdir -p /opt/oracle/instantclient
  rsync -a --delete "$ORACLE_IC/" /opt/oracle/instantclient/
fi

log "Python (venv) e dependencias"
[[ -x "$APP/venv/bin/python" ]] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q --upgrade pip
"$APP/venv/bin/pip" install -q -r "$APP/backend/requirements.txt"

chown -R redged:redged "$APP" "$DATA" "$LOGS"
chmod 750 "$APP/backend"
chmod 600 "$APP/backend/.env" 2>/dev/null || true

log "Servico (init.d + systemd), nginx e logrotate"
install -m 644 "$APP/deploy/linux/redged.service" /etc/systemd/system/redged.service
install -m 755 "$APP/deploy/linux/redged.init" /etc/init.d/redged
install -m 644 "$APP/deploy/linux/redged.logrotate" /etc/logrotate.d/redged
install -m 644 "$APP/deploy/linux/redged.nginx.conf" /etc/nginx/sites-available/redged
systemctl daemon-reload

if [[ $ACTIVATE -eq 1 ]]; then
  log "Ativando (nginx :8080 + redged)"
  ln -sf /etc/nginx/sites-available/redged /etc/nginx/sites-enabled/redged
  nginx -t
  systemctl enable redged nginx
  systemctl restart redged
  systemctl restart nginx
elif [[ $RESTART -eq 1 ]]; then
  log "Reiniciando"
  systemctl restart redged
  systemctl is-active --quiet nginx && systemctl reload nginx || true
fi

cat <<EOF

Concluido.
  Iniciar/parar:  sudo /etc/init.d/redged {start|stop|restart|status}
  Logs:           /var/log/redged/   (journalctl -u redged)
  Atualizar:      sudo $APP/deploy/linux/update-linux-service.sh --source <pasta>
EOF
