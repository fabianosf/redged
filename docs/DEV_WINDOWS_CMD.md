# Dev no Windows — janelas CMD e agente

## O que e normal

- **Dois terminais** (um `runserver`, outro `npm run dev`) = esperado.
- **Autoreload** do Django = dois processos `python.exe`, **uma** janela se voce iniciou um unico terminal.
- O **React/Vite** nao abre o agente ao subir; so HTTP quando voce usa Digitalizacao.

## O que costuma causar varias janelas CMD

| Causa | O que fazer |
|-------|-------------|
| `runserver` ou `npm run dev` **duplicado** (Cursor/IDE, varios cliques) | Liberar portas 8000/5173 ou usar `scripts/dev-windows.ps1` |
| **`Instalar-RedGED-Agente.cmd`** executado por engano | So para instalar agente; nao e "iniciar o RedGED" |
| Tarefa **RedGEDScanAgent** (agente) | Usa `pythonw` (sem console); reinstalar com `install-windows.ps1` se misconfigurada |
| **NAPS2 / PowerShell** ao listar scanners | Corrigido com `CREATE_NO_WINDOW` no backend/agente (reinstale agente apos atualizar) |

## Subir dev recomendado

```powershell
cd C:\...\ged-openrio\redged
.\scripts\dev-windows.ps1
```

`-NoReload` — um processo Django a menos.

## Diagnostico rapido

```powershell
Get-ScheduledTask -TaskName "RedGEDScanAgent" -ErrorAction SilentlyContinue
Get-NetTCPConnection -LocalPort 8000,5173,8765 -State Listen -ErrorAction SilentlyContinue
```
