# Checklist go-live — agente por posto

Marque por **posto crítico** (PC com scanner USB ou **Imprimir (padrão)**). Impressão só pelo diálogo do navegador não exige agente.

## Servidor

- [ ] `REDGED_AGENT_ENABLED=1` e `REDGED_AGENT_URL=http://127.0.0.1:8765` em `backend/.env`
- [ ] `docker compose up -d --force-recreate` (ou `scripts/server-deploy.sh IP`)
- [ ] Operadores acessam pela **mesma URL** documentada (com porta)
- [ ] Banner **Preparar este computador** visível após login (admin teste)

## Posto (após instalador)

- [ ] `/health` com header `Origin` = URL do RedGED → `status: ok`
- [ ] Pareamento automático no navegador (sem “origem não permitida”)
- [ ] **Atualizar scanner** → dispositivo **Estação** (se scanner USB local)
- [ ] Digitalizar 1 página → **Processar lote** (fluxo completo ou teste)
- [ ] **Enviar arquivo** testado (fallback)
- [ ] **Imprimir** (diálogo) OK
- [ ] **Imprimir (padrão)** OK (se impressora padrão configurada no app)

## Suporte interno (documentar para TI)

| Sintoma | Ação |
|---------|------|
| Origem não permitida | Reinstalar instalador **logado** na URL correta ou editar `AGENT_ALLOWED_ORIGINS` |
| Agente offline | Windows: tarefa `RedGEDScanAgent`. Linux: `systemctl --user status redged-scan-agent` |
| Scanner não lista | NAPS2/driver (Win) ou `scanimage -L` (Linux); grupo `scanner` no Linux |
| Só imprime pelo diálogo | Normal sem agente; agente opcional |

Detalhes: [CONFIGURAR_IMPRESSORA_ESTACAO.md](CONFIGURAR_IMPRESSORA_ESTACAO.md), [IMPLANTACAO_AGENTE_POSTOS.md](IMPLANTACAO_AGENTE_POSTOS.md).
