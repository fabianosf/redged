#!/usr/bin/env bash
# Instala o RedGED Scan Agent como servico systemd de USUARIO (estacao Linux com scanner USB).
# Uso: ./install-linux.sh [--origins https://redged.suaempresa.com.br] [--port 8765]
# Requisitos: python3 (>= 3.10), python3-venv, sane-utils (scanimage), sane-airscan (opcional).
set -euo pipefail

ORIGINS="http://localhost:5173"
PORT="8765"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --origins) ORIGINS="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    *) echo "Argumento desconhecido: $1" >&2; exit 2 ;;
  esac
done

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${HOME}/.local/share/redged-agent"
CONFIG_DIR="${HOME}/.redged-agent"

command -v python3 >/dev/null || { echo "python3 nao encontrado." >&2; exit 1; }
command -v scanimage >/dev/null || echo "Aviso: scanimage nao encontrado (sudo apt install sane-utils sane-airscan)." >&2

BACKEND_SRC="${HERE}/../backend/core/scanner_backends"
[[ -f "${BACKEND_SRC}/registry.py" ]] || BACKEND_SRC="${HERE}/vendor/core/scanner_backends"
[[ -f "${BACKEND_SRC}/registry.py" ]] || { echo "Codigo dos scanners nao encontrado." >&2; exit 1; }

mkdir -p "${INSTALL_DIR}/vendor/core" "${CONFIG_DIR}"
cp "${HERE}/redged_scan_agent.py" "${HERE}/backends_shim.py" "${HERE}/requirements.txt" "${INSTALL_DIR}/"
cp "${HERE}/printing.py" "${INSTALL_DIR}/" 2>/dev/null || true
rm -rf "${INSTALL_DIR}/vendor/core/scanner_backends"
cp -r "${BACKEND_SRC}" "${INSTALL_DIR}/vendor/core/scanner_backends"
find "${INSTALL_DIR}/vendor" -name "__pycache__" -type d -prune -exec rm -rf {} +

[[ -d "${INSTALL_DIR}/.venv" ]] || python3 -m venv "${INSTALL_DIR}/.venv"
"${INSTALL_DIR}/.venv/bin/pip" install --quiet --upgrade pip
"${INSTALL_DIR}/.venv/bin/pip" install --quiet -r "${INSTALL_DIR}/requirements.txt"

merge_origins() {
  local existing="$1"
  local incoming="$2"
  python3 - <<'PY' "$existing" "$incoming"
import sys
seen = {}
for part in sys.argv[1:]:
    for item in part.split(","):
        value = item.strip().rstrip("/")
        if value:
            seen[value] = True
for item in ("http://localhost:5173", "http://127.0.0.1:5173"):
    seen[item] = True
print(",".join(seen.keys()))
PY
}

MERGED_ORIGINS="${ORIGINS}"
if [[ -f "${CONFIG_DIR}/agent.env" ]]; then
  CURRENT=$(grep -E '^AGENT_ALLOWED_ORIGINS=' "${CONFIG_DIR}/agent.env" | head -1 | cut -d= -f2- || true)
  MERGED_ORIGINS="$(merge_origins "${CURRENT}" "${ORIGINS}")"
fi
cat > "${CONFIG_DIR}/agent.env" <<EOF
# Configuracao do RedGED Scan Agent
AGENT_ALLOWED_ORIGINS=${MERGED_ORIGINS}
AGENT_PORT=${PORT}
# REDGED_ESCL_NETWORK_HOSTS=192.168.0.50
EOF
chmod 600 "${CONFIG_DIR}/agent.env"
echo "Origens permitidas: ${MERGED_ORIGINS}"

UNIT_DIR="${HOME}/.config/systemd/user"
mkdir -p "${UNIT_DIR}"
sed "s|@INSTALL_DIR@|${INSTALL_DIR}|g" "${HERE}/redged-scan-agent.service" > "${UNIT_DIR}/redged-scan-agent.service"

systemctl --user daemon-reload
systemctl --user enable --now redged-scan-agent.service
# mantem o servico ativo mesmo sem sessao grafica aberta
loginctl enable-linger "${USER}" 2>/dev/null || true

sleep 1
echo
echo "Agente instalado: http://127.0.0.1:${PORT}"
echo "Token de pareamento (cole em RedGED > Digitalizacao > Agente local):"
"${INSTALL_DIR}/.venv/bin/python" "${INSTALL_DIR}/redged_scan_agent.py" --show-token
echo
echo "Permissao USB: o usuario precisa estar no grupo 'scanner' (sudo usermod -aG scanner ${USER})."
