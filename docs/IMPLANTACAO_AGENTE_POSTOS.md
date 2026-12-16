# Implantação do agente RedGED por posto

Complemento operacional ao [CONFIGURAR_IMPRESSORA_ESTACAO.md](CONFIGURAR_IMPRESSORA_ESTACAO.md). Use após o servidor estar com `REDGED_AGENT_ENABLED=1` e `docker compose up -d --force-recreate` (ou `./scripts/server-deploy.sh SEU_IP`).

**Versão para imprimir / PDF:** abra [INSTALACAO_AGENTE_POSTOS.html](INSTALACAO_AGENTE_POSTOS.html) no navegador e use *Imprimir → Salvar como PDF* (passo a passo Windows e Linux).

## Servidor (uma vez)

1. Em `backend/.env`:

```env
REDGED_AGENT_ENABLED=1
REDGED_AGENT_URL=http://127.0.0.1:8765
```

2. Ajuste `DJANGO_ALLOWED_HOSTS` e `DJANGO_CSRF_TRUSTED_ORIGINS` para a URL que os operadores usam (IP/hostname **com porta**, ex. `:8080`).

3. Suba ou recrie os containers:

```bash
cd /caminho/redged
docker compose up -d --force-recreate
# ou
./scripts/server-deploy.sh 192.168.x.x
```

4. Valide: login no RedGED → menu **Configuracoes** → aba **Este posto** (instaladores Windows/Linux).

Os instaladores **nao** aparecem em todas as paginas; o aviso de novo scanner/impressora continua so em **Digitalizacao e arquivos**.

## Windows 8.1 e postos legados

O instalador atual (`RedGED-Agent-Setup.exe`, PyInstaller + NAPS2) é o suportado para **todas** as estações Windows x64, incluindo 8.1. Não use o pacote legado `.cmd` (exige Python no posto).

**Pré-requisitos (já vêm dentro do Setup):** o instalador verifica e instala sozinho, só quando faltarem:

| Componente | Para quê | Observação |
|------------|----------|------------|
| Microsoft Visual C++ 2015–2022 x64 (com Universal CRT) | Sem ele o `redged-agent.exe` fecha ao abrir (comum no Windows 8.1) | Se falhar no modo *Todos os usuários*, o Setup para com mensagem |
| .NET Framework 4.8 (offline) | NAPS2 7.5.3, usado para digitalizar no Windows 8.1 | Pode levar vários minutos e pedir reinício |

- No modo *Todos os usuários* o Setup já está elevado e instala direto.
- No modo *Só meu usuário* o Setup pergunta e pede **UAC só para o componente**. Se recusar, a instalação segue e o motivo fica no diagnóstico.
- Se um componente pedir reinício, o Setup oferece reiniciar no fim; o agente sobe no próximo logon.
- Windows 8.1 precisa do update **KB2919355** (Windows Update) para o VC++ instalar.
- SmartScreen/antivírus: se o Setup for bloqueado, *Mais informações → Executar mesmo assim* ou exceção na pasta do agente (TI).
- O Setup ficou com ~210 MB por levar esses componentes.

**Instalação:** extrair o zip (`origins.txt` ao lado do `.exe`), executar `RedGED-Agent-Setup.exe`, escolher no assistente:

| Opção no Setup | Admin? | Quem usa o agente |
|----------------|--------|-------------------|
| **Só meu usuário** | Não | Apenas o perfil Windows que instalou |
| **Todos os usuários deste PC** | Sim (aceitar UAC ao avançar no assistente) | Qualquer perfil no mesmo PC, sem reinstalar |

Depois: **Acesso à rede local** no Chrome/Edge, Ctrl+F5 no RedGED.

**Posto compartilhado:** escolha **Todos os usuários** e confirme a elevação **UAC** quando o instalador solicitar (uma vez no computador).

**Diagnóstico:** `Test-NetConnection 127.0.0.1 -Port 8765`; log em `%LOCALAPPDATA%\RedGED\.redged-agent\agent.log` (só meu usuário) ou `%ProgramData%\RedGED\.redged-agent\agent.log` (todos). O `/health` inclui `platform_details.install_scope` (`user` ou `machine`).

### Pasta `install-diagnostics`

Ao fim de toda instalação o Setup grava `install-diagnostics\ultima-instalacao.txt` na pasta de config:

- Só meu usuário: `%LOCALAPPDATA%\RedGED\.redged-agent\install-diagnostics\ultima-instalacao.txt`
- Todos os usuários: `%ProgramData%\RedGED\.redged-agent\install-diagnostics\ultima-instalacao.txt`

O arquivo traz o resultado (OK, PENDENTE de reinício ou FALHOU), o estado do VC++/UCRT e do .NET (com código de saída), se o processo e a porta 8765 estão ativos, as origens do `agent.env`, o que fazer e as últimas 50 linhas do `agent.log`. Uma linha `FALHA_INICIO:` no log indica que o agente abriu e quebrou ao iniciar; log vazio indica que ele nem chegou a abrir (normalmente VC++/UCRT ou antivírus). Em caso de problema, envie esse arquivo ao suporte.

## Cada posto (Windows)

1. Impressora/scanner com driver do fabricante funcionando no Windows (o NAPS2 já vem dentro do instalador).
2. Operador **logado** no RedGED pela URL oficial do servidor.
3. **Configuracoes** → **Este posto** → **Instalador Windows** ou **Instalador Linux** (ou `GET .../instalador/?platform=windows|linux`).
4. Extrair o zip → executar **`RedGED-Agent-Setup.exe`**. **Sem ser administrador:** escolha *Só meu usuário*. **Posto compartilhado:** *Todos os usuários deste PC* e aceite o **UAC**. Sem o `.exe` no servidor, cai no legado `.cmd` (exige Python).
5. Chrome/Edge: aceitar **Acesso à rede local** na primeira vez.
6. F5 → pareamento automático no navegador de cada usuário → aceitar configurar dispositivos.

### Gerar e publicar o `RedGED-Agent-Setup.exe` (TI, uma vez por versão)

No Windows de build (precisa de internet só nesta etapa):

```powershell
powershell -ExecutionPolicy Bypass -File .\agent\build\build-agent-windows.ps1
```

Resultado: `agent\installer\RedGED-Agent-Setup.exe` (~60 MB, PyInstaller + NAPS2 + Inno Setup). O script faz um teste de fumaça do agente congelado (`/health` com `naps2_found=True`). Depois `scripts\pack-for-linux.ps1` inclui o `.exe` no pacote e o `Dockerfile` o copia para a imagem (`COPY agent/ /app/agent/`). O servidor monta o zip com o `.exe` + `origins.txt` personalizado por origem.

Instalação silenciosa em massa (GPO/Intune): `RedGED-Agent-Setup.exe /VERYSILENT /ORIGINS=http://servidor:8080`.

### Assinatura digital e antivírus

O executável **não está assinado**: SmartScreen e alguns antivírus podem alertar. Para eliminar o alerta:

1. Assinar `RedGED-Agent-Setup.exe` e `redged-agent.exe` com certificado de code signing (OV/EV), ex.: `signtool sign /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /f cert.pfx /p SENHA RedGED-Agent-Setup.exe`.
2. Sem certificado: pedir ao TI do cliente uma exclusão/allowlist por caminho (`%LOCALAPPDATA%\RedGEDAgent`) ou hash SHA256 do instalador, e enviar o arquivo à Microsoft (<https://www.microsoft.com/wdsi/filesubmission>) como falso positivo.

### Erro 403 / CORS em `127.0.0.1:8765/health`

Sintoma no console do navegador: `blocked by CORS policy ... 403 (Forbidden)` vindo de `http://servidor:8080`. O agente está no ar, mas a origem (com porta) não está em `AGENT_ALLOWED_ORIGINS`.

1. `type %ProgramData%\RedGED\.redged-agent\agent.env` e confira a linha `AGENT_ALLOWED_ORIGINS=` (deve ter exatamente a URL do navegador, ex.: `http://192.168.0.100:8080`, sem barra final).
2. Corrija, encerre `redged-agent.exe` e abra **RedGED Agente de Posto** no menu Iniciar (ou aguarde a tarefa agendada). Ou baixe o instalador de novo (logado, pela mesma URL) e reinstale.
3. No servidor, o `docker/nginx.conf` deve usar `proxy_set_header Host $http_host;` (e `X-Forwarded-Host`), senão a porta se perde. O link do instalador também envia `origin=` com a origem exata do navegador.

### Validação em PC limpo

1. Instalar com o `.exe` do zip baixado do servidor.
2. `Test-NetConnection 127.0.0.1 -Port 8765` → `TcpTestSucceeded : True`.
3. `Invoke-RestMethod http://127.0.0.1:8765/health -Headers @{Origin="http://servidor:8080"}` → `status=ok`, `naps2_found=True`.
4. F5 no RedGED → *Agente online: N scanner(s) e M impressora(s)*.
5. Em falha: log conforme o escopo — `%LOCALAPPDATA%\RedGED\.redged-agent\agent.log` (só meu usuário) ou `%ProgramData%\RedGED\.redged-agent\agent.log` (todos).
6. Posto compartilhado: após instalacao por Maria, usuario João so precisa Ctrl+F5 (pareamento no navegador dele).

### Roteiro manual — escopo usuário vs máquina (QA / TI)

| Cenário | Passos | Resultado esperado |
|---------|--------|-------------------|
| **Usuário comum** | Setup sem admin → *Só meu usuário* → concluir | Agente em `%LOCALAPPDATA%\RedGED Agent\`; `/health` com `install_scope=user`; log em AppData |
| **Outro perfil (modo usuário)** | Logar como outro usuário **sem** reinstalar | Agente **não** responde em 8765 (cada perfil precisa do Setup no modo usuário) |
| **Admin / posto compartilhado** | Setup → *Todos os usuários deste PC* → confirmar **UAC** | Instalação em `Program Files`; `/health` com `install_scope=machine`; HKLM Run; log em ProgramData |
| **Segundo perfil (modo máquina)** | Outro usuário: abrir RedGED (mesmo PC) | Autostart do agente; `Test-NetConnection` OK; digitalização sem reinstalar Setup |
| **Regressão Win 8.1** (se houver PC) | Repetir modo usuário ou máquina conforme posto | NAPS2 legado no bundle; agente sobe e lista scanner |

Confirme no navegador (F12 → rede) que `GET http://127.0.0.1:8765/health` traz `platform_details.install_scope` coerente com a opção escolhida no assistente.

### `AGENT_ALLOWED_ORIGINS` (Windows)

Arquivo: `%ProgramData%\RedGED\.redged-agent\agent.env`

- O instalador grava a origem da URL usada no navegador ao baixar (sem barra final).
- Várias URLs (IP + DNS): separe por vírgula, ex.:

```env
AGENT_ALLOWED_ORIGINS=http://192.168.0.100:8080,http://srv-af-des01.grbf.dom:8080
```

- Após editar: encerrar `redged-agent.exe` (Gerenciador de Tarefas) e abrir **RedGED Agente de Posto** no menu Iniciar (ou aguardar reboot/logon; tarefas `RedGEDScanAgent` / `RedGEDScanAgentLogon`).

Reinstalar pelo instalador **logado** na URL que faltou é mais simples que editar manualmente.

## Cada posto (Linux estação)

1. **Uma vez, pelo administrador** (só se faltar): `sudo apt install -y cups-client sane-utils sane-airscan`. Scanner USB: `sudo usermod -aG scanner "$USER"` → logout/login. Scanner de rede (eSCL) não precisa disso.
2. **Configuracoes** → **Instalador Linux** (ou `.../instalador/?platform=linux`) → o arquivo `Instalar-RedGED-Agente.sh` baixa já com a origem gravada.
3. No posto, **sem sudo, sem Python, sem internet**: `bash Instalar-RedGED-Agente.sh` (ou `chmod +x` e `./Instalar-RedGED-Agente.sh`).
4. Serviço: `systemctl --user status redged-scan-agent.service` (ou autostart em `~/.config/autostart/redged-agent.desktop`). Log: `~/.redged-agent/agent.log`.

### Gerar o `Instalar-RedGED-Agente.sh` (TI, por versão)

Precisa de Docker (pode ser o próprio servidor): `./agent/build/build-agent-linux.sh`. Usa a imagem `python:3.12-slim-bullseye` (glibc 2.31), congela o agente com PyInstaller, testa `/health` e gera `agent/installer/Instalar-RedGED-Agente.sh` (~20 MB, agente embutido). O `scripts\pack-for-linux.ps1` o inclui no pacote e o `Dockerfile` o copia para a imagem; o servidor grava a origem no cabeçalho a cada download.

### `AGENT_ALLOWED_ORIGINS` (Linux)

Arquivo: `~/.redged-agent/agent.env` — mesmas regras do Windows.

Manual a partir do repositório:

```bash
cd /caminho/redged/agent
chmod +x install-linux.sh
./install-linux.sh --origins "http://192.168.0.100:8080,http://hostname:8080"
```

### `enable-linger` (Linux)

Para o agente continuar após logout do usuário gráfico:

```bash
loginctl enable-linger "$USER"
systemctl --user restart redged-scan-agent.service
```

Sem linger, o agente para quando a sessão do usuário encerra.

## Postos que só imprimem pelo diálogo

Com `REDGED_AGENT_ENABLED=1` no servidor, o banner pode aparecer, mas **não é obrigatório** instalar o agente se o operador usa apenas **Imprimir** (diálogo do navegador) e **Enviar arquivo** (sem scanner USB local).

## Multifuncional só na rede

Cadastre no servidor `REDGED_ESCL_NETWORK_HOSTS` em `backend/.env` — não substitui o agente para scanner USB no PC.

## Verificação rápida no posto

**Windows (PowerShell):**

```powershell
$origin = "http://SEU_SERVIDOR:8080"
Invoke-RestMethod -Uri "http://127.0.0.1:8765/health" -Headers @{ Origin = $origin }
```

**Linux:**

```bash
curl -s -H "Origin: http://SEU_SERVIDOR:8080" http://127.0.0.1:8765/health | python3 -m json.tool
```

Esperado: `"status": "ok"`. Se `403` ou origem não permitida → corrigir `AGENT_ALLOWED_ORIGINS` ou reinstalar logado.

## Referências

- [GO_LIVE_AGENTE_CHECKLIST.md](GO_LIVE_AGENTE_CHECKLIST.md)
- Instaladores: [`agent/install-windows.ps1`](../agent/install-windows.ps1), [`agent/install-linux.sh`](../agent/install-linux.sh)
