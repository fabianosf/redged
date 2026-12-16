# Promover homolog → produção

Compara o código instalado em dois servidores Linux e, após confirmação, atualiza **produção** com o pacote da **homolog** (sem copiar `.env` nem `venv`).

## Scripts

| Arquivo | Função |
|---------|--------|
| [`scripts/script_promover_producao.ps1`](../scripts/script_promover_producao.ps1) | Orquestra no Windows: SSH + comparar + aplicar |
| [`scripts/linux/redged-app-manifest.sh`](../scripts/linux/redged-app-manifest.sh) | SHA256 por arquivo deployável |
| [`scripts/linux/promote-redged-bundle.sh`](../scripts/linux/promote-redged-bundle.sh) | Tar na homolog, `scp` + `update-linux-service.sh` na produção |

## Pré-requisitos

1. **Homolog** com `frontend/dist` buildado (`npm run build` ou deploy de homolog).
2. Seu PC alcança **homolog** e **produção** por SSH (senha interativa).
3. Modo padrão: **homolog envia direto** para produção — na homolog, uma vez:

   ```bash
   ssh-copy-id usuario@host-producao
   ```

   Se não houver chave homolog→prod, use `-ViaPcBridge` (pacote passa pelo PC).

4. Copie [`deploy-producao.config.example.ps1`](../scripts/deploy-producao.config.example.ps1) para `scripts/deploy-producao.config.ps1` com host/usuário de produção.

## Uso

```powershell
cd D:\redged\ged-openrio\redged\scripts

# Só comparar (manifestos SHA256)
.\script_promover_producao.ps1

# Comparar e aplicar (pede digitar SIM)
.\script_promover_producao.ps1 -Apply

# Gerar tar na homolog sem enviar (--dry-run no promote bash)
.\script_promover_producao.ps1 -Apply -DryRun

# Pacote pelo PC (sem scp homolog->prod)
.\script_promover_producao.ps1 -Apply -ViaPcBridge

# Tar sem agent/dist/*.exe
.\script_promover_producao.ps1 -SkipAgentInstaller
```

## O que entra no pacote

- `backend/`, `frontend/dist/`, `deploy/`, `docs/`, `agent/` (sem `build/`, sem `.env`)
- Na produção: [`update-linux-service.sh`](../deploy/linux/update-linux-service.sh) faz `pip install` no venv existente e **reinicia** `redged` — **não** sobrescreve `backend/.env`.

## O que o script não faz

- Migrar banco MariaDB
- Copiar `.env` da homolog para produção
- Substituir Oracle Instant Client (só se estiver no tar de `agent`/docs; IC em `/opt/oracle` é separado)

## Checklist pós-promoção

1. `http://HOST_PROD:8080` — login
2. Ctrl+F5 no navegador
3. Testar Caixas/Guias e Digitalização se usar agente
4. `sudo journalctl -u redged -n 50 --no-pager` se algo falhar

Ver também: [MIGRACAO_LINUX_NOVO_SERVIDOR.md](MIGRACAO_LINUX_NOVO_SERVIDOR.md).