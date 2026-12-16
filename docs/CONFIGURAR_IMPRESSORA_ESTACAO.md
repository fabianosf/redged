# Configurar impressora no RedGED (Windows e Linux)

Este guia explica como imprimir **documentos digitalizados de um lote** usando a impressora **do computador em que você abre o navegador**. O RedGED no servidor (Docker/Linux) **não** substitui a impressora local do seu PC.

---

## Conceitos

| O quê | Onde fica |
|-------|-----------|
| Aplicacao web RedGED | Servidor (ex.: `http://192.168.0.100:8080`) |
| Impressora usada | **PC do operador** (Windows ou Linux) |
| Agente local (opcional) | `http://127.0.0.1:8765` **somente neste PC** |

### Duas formas de imprimir no app

1. **Imprimir** — abre o **diálogo de impressão do navegador**. Lista as impressoras instaladas no Windows ou Linux. **Não exige** instalar o agente.
2. **Imprimir (padrão)** — envia o PDF direto para a **impressora padrão da estação**, configurada no RedGED. **Exige** o agente local instalado e pareado.

Fluxo resumido:

```
Navegador (RedGED) → baixa PDF do documento do lote
  → [Imprimir]        → diálogo do SO / navegador
  → [Imprimir padrão] → agente 127.0.0.1:8765 → impressora local
```

A impressão **só ocorre quando você clica** em um desses botões, em **um** documento. Não há impressão automática ao abrir o site ou ao digitalizar.

---

## Modo zero instalação (recomendado se você só imprime)

O RedGED **não consegue** mostrar uma lista de impressoras dentro da página (regra de segurança do navegador). A “detecção automática” da impressora acontece quando você clica **Imprimir** e o **Windows ou Linux** abre o diálogo com as impressoras **deste PC** — igual ao LibreOffice.

### No servidor (administrador)

Em `backend/.env`:

```env
REDGED_AGENT_ENABLED=0
```

Recrie o container: `docker compose up -d --force-recreate`.

Efeito nos postos:

- Sem banner “Baixar instalador” nem agente local.
- Só o botão **Imprimir** (sem **Imprimir (padrão)**).
- Texto na digitalização lembrando que as impressoras aparecem no diálogo do sistema.

### Nos postos (Windows ou Linux)

1. Impressora já instalada no sistema.
2. Abrir o RedGED **neste PC** → login → lote → documento → **Imprimir**.
3. Escolher a impressora no diálogo → OK.

No app (modo sem agente), a digitalização mostra um aviso com link para este guia em **`/docs/CONFIGURAR_IMPRESSORA_ESTACAO.md`** (mesma URL do servidor RedGED).

### Scanner sem agente no PC

| Cenário | Solução |
|---------|---------|
| Scanner USB **neste PC** | Não funciona sem agente. Ative `REDGED_AGENT_ENABLED=1` e instale o agente, **ou** digitalize em outro PC com agente e envie o PDF. |
| Enviar PDF/imagem | **Enviar arquivo** na digitalização (sempre disponível). |
| Scanner USB **no servidor Linux** | `docker-compose.scanner.yml` — operadores veem “Servidor” na lista. |
| Multifuncional **na rede** | `REDGED_ESCL_NETWORK_HOSTS` no `.env` do servidor. |

Para voltar a detectar impressora/scanner local com confirmação no app: `REDGED_AGENT_ENABLED=1` e instalador por posto (seções Windows/Linux abaixo).

---

## Pré-requisitos (Windows e Linux)

1. Impressora **já instalada no sistema** e funcionando (página de teste fora do RedGED).
2. Abrir o RedGED **no mesmo PC** onde a impressora está (USB ou driver de rede **nesta máquina**).
3. Fazer **login** no RedGED.
4. Use a URL que sua empresa publicou, por exemplo:
   - `http://192.168.0.100:8080`
   - `http://srv-af-des01.grbf.dom:8080`

> **Não confunda:** o servidor Docker (`192.168.0.100`) hospeda o site. O agente de impressão vai no **posto de trabalho**, não no servidor — a menos que a impressora USB esteja fisicamente ligada **ao servidor**.

---

# Windows

## 1. Impressora no Windows

1. Instale o driver da impressora (HP, multifuncional, etc.).
2. **Configurações → Bluetooth e dispositivos → Impressoras e scanners** — confira se a impressora aparece.
3. Imprima uma **página de teste** pelo Windows.

## 2. Imprimir pelo RedGED (sem agente — recomendado para começar)

1. Acesse o RedGED neste PC e entre com seu usuário.
2. Vá em **Digitalização e arquivos**.
3. Selecione o **lote** e localize o **documento** (PDF).
4. Clique em **Imprimir**.
5. No diálogo do Windows/navegador, escolha a impressora, cópias e páginas → **Imprimir**.

Pronto. Nada mais é obrigatório para imprimir guias/documentos do lote.

## 3. Imprimir (padrão) com agente (opcional)

Use se quiser enviar direto à impressora padrão sem passar pelo diálogo, e para o app **reconhecer** a impressora na estação.

### 3.1 Pré-requisitos

- **Nada além do instalador**: o `RedGED-Agent-Setup.exe` já traz o agente e o NAPS2 (motor de digitalização). Não precisa de Python, de administrador nem de internet.
- Driver do scanner/impressora do fabricante instalado e funcionando no Windows (TWAIN/WIA para scanner).
- (Recomendado) [SumatraPDF](https://www.sumatrapdfreader.org/) — impressão silenciosa mais estável pelo agente.
- Se o servidor ainda não tem o `RedGED-Agent-Setup.exe`, o download cai no pacote legado (`Instalar-RedGED-Agente.cmd`), que exige Python 3.10+.

### 3.2 Instalar o agente

1. Logado no RedGED: menu **Configuracoes** → aba **Este posto** → **Instalador Windows** (ou **Instalador Linux** para outro posto).

   Ou acesse (mesma sessão logada):

   `http://SEU_SERVIDOR:8080/api/estacao/agente/instalador/?platform=windows`

2. Extraia o `.zip` (contém `RedGED-Agent-Setup.exe`, `origins.txt` e `LEIA-ME.txt`; mantenha os arquivos juntos).
3. Execute **`RedGED-Agent-Setup.exe`** (duplo clique, sem administrador). O agente é instalado em `%LOCALAPPDATA%\RedGEDAgent`, inicia com o Windows e sobe na hora.
   - Se o Windows SmartScreen avisar, clique em **Mais informações → Executar assim mesmo** (o executável ainda não é assinado digitalmente; veja `IMPLANTACAO_AGENTE_POSTOS.md`).
4. O agente escuta em `http://127.0.0.1:8765`. Não é preciso reiniciar o PC.

O instalador lê `origins.txt` (a URL do RedGED que você usou no navegador) e grava em `%USERPROFILE%\.redged-agent\agent.env` a variável **`AGENT_ALLOWED_ORIGINS`**. Se o `.exe` for executado sozinho, ele pergunta a URL do RedGED. Instalação silenciosa para TI: `RedGED-Agent-Setup.exe /VERYSILENT /ORIGINS=http://servidor:8080`.

### 3.3 Navegador

- No **Chrome/Edge**, na primeira vez que o site falar com `127.0.0.1`, aceite **Acesso à rede local** (Private Network Access).

### 3.4 Configurar impressora no RedGED

1. Recarregue a página (F5).
2. O app **pareia sozinho** com o agente (não precisa colar token).
3. Se aparecer: *“Detectamos [nome da impressora] neste computador. Deseja configurar no RedGED?”*
   - Clique **Sim, usar como padrão** (para impressora).
4. Em **Digitalização e arquivos**, no documento do lote, use **Imprimir (padrão)**.

Se não houver impressora padrão configurada, o app orienta a usar **Imprimir** (diálogo).

### 3.5 Verificar agente (PowerShell)

Substitua a origem pela URL que você usa no navegador:

```powershell
$origin = "http://192.168.0.100:8080"
Invoke-RestMethod -Uri "http://127.0.0.1:8765/health" -Headers @{ Origin = $origin }
```

Esperado: `status = ok`, `naps2_found = True` (motor de scanner embutido), `capabilities` contém `print`.

Reiniciar o agente: encerre `redged-agent.exe` no Gerenciador de Tarefas e abra **RedGED Agent** no menu Iniciar (ou reexecute o Setup).

Arquivo de configuração (se precisar incluir outra URL):

`%USERPROFILE%\.redged-agent\agent.env` → linha `AGENT_ALLOWED_ORIGINS=...`

Depois reinicie o agente. Log para suporte: `%USERPROFILE%\.redged-agent\agent.log`.

Erro **403 / CORS** no console (`127.0.0.1:8765/health` bloqueado): a URL do navegador (com porta) não está em `AGENT_ALLOWED_ORIGINS`. Corrija em `%USERPROFILE%\.redged-agent\agent.env` (ex.: `AGENT_ALLOWED_ORIGINS=http://192.168.0.100:8080`, sem barra final), reinicie o agente e dê Ctrl+F5.

Sintomas no RedGED (Configurações → Este posto): *Agente não detectado* → instalar/abrir o agente; *agente online, mas nenhum scanner detectado* → ligar o scanner e instalar o driver TWAIN/WIA; *agente online: N scanner(s)* → pronto.

---

# Linux (estação de trabalho)

Posto Linux **com impressora ligada a este PC** (não é o servidor Docker).

## 1. Impressora no Linux (CUPS)

Debian/Ubuntu:

```bash
sudo apt update
sudo apt install -y cups cups-client
```

- Configure a impressora pela interface gráfica da distro (**Configurações → Impressoras**) ou com `lpadmin` / `hp-setup` (HP).
- Teste:

```bash
lpstat -p -d
lp -d NOME_DA_IMPRESSORA /caminho/para/teste.pdf
```

## 2. Imprimir pelo RedGED (sem agente)

1. Abra Firefox ou Chromium **neste PC Linux**.
2. Acesse o RedGED, faça login.
3. **Digitalização e arquivos** → lote → documento → **Imprimir**.
4. Use o diálogo de impressão do navegador e escolha a impressora CUPS.

## 3. Imprimir (padrão) com agente (opcional)

### 3.1 Pré-requisitos

O instalador Linux é **um único script**, sem `sudo`, sem Python e sem internet no posto (Ubuntu 20.04+/Debian 11+). Nada a instalar para ele rodar. Só para **imprimir pelo agente** o sistema precisa do cliente CUPS (`lp`), e para **scanner USB** do SANE (scanner de rede eSCL não precisa). Se faltar algo, o script avisa no final; o administrador roda uma única vez:

```bash
sudo apt install -y cups-client sane-utils sane-airscan
```

Para **scanner USB** o usuário também precisa do grupo `scanner`:

```bash
sudo usermod -aG scanner "$USER"
# logout/login
```

### 3.2 Instalar o agente

**Pelo RedGED (recomendado):**

1. Logado no site, **Configuracoes** → **Instalador Linux**, ou:

   `http://SEU_SERVIDOR:8080/api/estacao/agente/instalador/?platform=linux`

2. Execute o arquivo baixado `Instalar-RedGED-Agente.sh` (sem `sudo`):

```bash
bash Instalar-RedGED-Agente.sh      # ou: chmod +x Instalar-RedGED-Agente.sh && ./Instalar-RedGED-Agente.sh
```

O script instala em `~/.local/share/redged-agent`, grava `~/.redged-agent/agent.env` com a origem do RedGED (a mesma URL usada no download), inicia o agente (systemd de usuário, ou `~/.config/autostart` se não houver) e testa `http://127.0.0.1:8765/health`. Reexecutar atualiza a instalação. Log: `~/.redged-agent/agent.log`. Fora do RedGED: `bash Instalar-RedGED-Agente.sh --origins http://servidor:8080`.

Sem o script no servidor, o download cai no `.zip` legado, que exige `python3-venv` e internet.

**Manual** (a partir do repositório):

```bash
cd /caminho/redged/agent
chmod +x install-linux.sh
./install-linux.sh --origins "http://192.168.0.100:8080,http://srv-af-des01.grbf.dom:8080"
```

### 3.3 Serviço do agente

```bash
systemctl --user status redged-scan-agent.service
systemctl --user restart redged-scan-agent.service
```

Para o agente continuar após logout (opcional):

```bash
loginctl enable-linger "$USER"
```

Configuração: `~/.redged-agent/agent.env` (`AGENT_ALLOWED_ORIGINS`, `AGENT_PORT=8765`).

### 3.4 Configurar impressora no RedGED

1. Recarregue o RedGED no navegador **deste PC**.
2. Aceite pareamento automático.
3. No prompt *“Detectamos [impressora]…”* → **Sim, usar como padrão**.
4. Use **Imprimir (padrão)** no documento; ou **Imprimir** para o diálogo do navegador.

### 3.5 Verificar agente

```bash
curl -s -H "Origin: http://192.168.0.100:8080" http://127.0.0.1:8765/health | python3 -m json.tool
```

Listar impressoras vistas pelo CUPS (no terminal):

```bash
lpstat -p
```

---

# Tabela comparativa

| Item | Windows | Linux (estação) |
|------|---------|-----------------|
| Imprimir (sem agente) | Diálogo do navegador / Windows | Diálogo do Firefox/Chromium |
| Instalador do agente | `.zip` → `RedGED-Agent-Setup.exe` | `Instalar-RedGED-Agente.sh` (um arquivo) |
| Agente escuta em | `127.0.0.1:8765` | `127.0.0.1:8765` |
| Serviço do agente | Tarefa agendada `RedGEDScanAgent` | `systemctl --user` `redged-scan-agent.service` |
| Impressão via agente | SumatraPDF ou fallback PrintTo | `lp -d impressora` (CUPS) |
| Config do agente | `%USERPROFILE%\.redged-agent\agent.env` | `~/.redged-agent/agent.env` |

---

# Solução de problemas

| Sintoma | O que fazer |
|---------|-------------|
| **Origem não permitida** / agente não pareia | Reinstale o agente pelo instalador baixado **logado** no RedGED, ou edite `AGENT_ALLOWED_ORIGINS` incluindo a URL exata (com `:8080`, sem barra final) e reinicie agente/tarefa. |
| **Agente não detectado** | Windows: Tarefa `RedGEDScanAgent`. Linux: `systemctl --user status redged-scan-agent.service`. |
| **Nenhuma impressora padrão configurada** | Use **Imprimir** (diálogo) ou aceite de novo o prompt de configuração da estação. |
| **Imprimir (padrão) falha no Windows** | Instale SumatraPDF ou defina `REDGED_SUMATRA` em `agent.env` apontando para o `.exe`. |
| **Imprimir (padrão) falha no Linux** | `lpstat -p`; teste `lp -d NOME arquivo.pdf`; instale `cups-client`. |
| Impressora no servidor, operador em outro PC | Instale o agente **no PC do operador** onde o navegador abre; o servidor não “vê” USB do Windows. |
| Saiu muitas folhas | Só um documento por clique; várias folhas = PDF multipágina ou várias **cópias** no diálogo. Não há impressão em lote automática. |

---

# Referências no repositório

- Roll-out multi-posto: [IMPLANTACAO_AGENTE_POSTOS.md](IMPLANTACAO_AGENTE_POSTOS.md) (`AGENT_ALLOWED_ORIGINS`, `enable-linger`)
- Checklist go-live: [GO_LIVE_AGENTE_CHECKLIST.md](GO_LIVE_AGENTE_CHECKLIST.md)
- Validação rápida: [`scripts/validate-agent-posto.ps1`](../scripts/validate-agent-posto.ps1) (Windows), [`scripts/validate-agent-posto.sh`](../scripts/validate-agent-posto.sh) (Linux)
- Instaladores: [`agent/install-windows.ps1`](../agent/install-windows.ps1), [`agent/install-linux.sh`](../agent/install-linux.sh)
- Impressão no agente: [`agent/printing.py`](../agent/printing.py)
- Visão geral digitalização/estação: [`README.md`](../README.md) (secao *Scanner e impressora no PC de quem acessa*)
