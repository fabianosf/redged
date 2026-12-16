#!/usr/bin/env bash
# Atualiza o RedGED ja instalado: copia codigo, instala dependencias e reinicia.
# Uso: sudo /opt/redged/deploy/linux/update-linux-service.sh --source /caminho/do/codigo
set -euo pipefail
exec "$(dirname "${BASH_SOURCE[0]}")/install-linux-service.sh" --skip-packages --restart "$@"
