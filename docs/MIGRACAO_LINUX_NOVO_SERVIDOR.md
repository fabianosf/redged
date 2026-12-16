# Migrar RedGED: homolog -> novo Linux (mesmo DB_REDGED)

Guia para **copiar a aplicacao ja instalada na homolog** para **outra maquina Linux** (mesmo SO, ex.: Ubuntu 24.04), reusando o **mesmo MariaDB `DB_REDGED` remoto**. Nao ha dump/restore de banco.

Fluxo principal: **servidor homolog -> servidor novo** (tar/`scp`). Nao exige rebuild no Windows.

Modelo de runtime no destino: **systemd + nginx na porta 8080**. Ver tambem [IMPLANTACAO_LINUX_SERVICO.md](IMPLANTACAO_LINUX_SERVICO.md).

```mermaid
flowchart LR
  Homolog["homolog_/opt/redged"] -->|scp_tar_sem_venv| Novo[Novo_Linux]
  Homolog -->|scp_instantclient| Novo
  Novo --> Install["install-linux-service.sh"]
  Install --> App["/opt/redged"]
  App --> DB[DB_REDGED_remoto]
  App --> Oracle[Oracle_Globus]
  App --> Wasabi[Wasabi_S3]
```

---

## 1. Onde esta o projeto na homolog

Servidor de referencia: **192.168.0.100** (Ubuntu 24.04). Acesso: `http://192.168.0.100:8080`.

| Item | Caminho |
|------|---------|
| **Aplicacao** | **`/opt/redged`** |
| Backend | `/opt/redged/backend` |
| `.env` (segredos) | `/opt/redged/backend/.env` |
| Frontend buildado | `/opt/redged/frontend/dist` |
| Scripts de servico | `/opt/redged/deploy/linux/` |
| Venv Python | `/opt/redged/venv` (**nao copiar** — recriar no destino) |
| Media local (opcional) | `/var/lib/redged/media` |
| Logs | `/var/log/redged/` |
| Oracle Instant Client | `/opt/oracle/instantclient` |

No destino, apos a instalacao, a arvore fica igual (`/opt/redged`, `/opt/oracle/instantclient`, etc.).

---

## 2. Seguranca (obrigatorio)

- **Nunca** versionar `backend/.env` no Git, nem colar senhas/chaves em chat, ticket ou e-mail.
- Transferir o `.env` **separado** do tarball da aplicacao, so por `scp` (ou canal criptografado).
- No destino final: `/opt/redged/backend/.env` com dono `redged` e permissao **600**.
- Nao incluir `venv/` nem logs no pacote.
- Apos instalar, **apague** `/tmp/redged-app.tgz`, `/tmp/oracle-ic.tgz`, `/tmp/redged.env.xfer` e copias na home.
- Firewall: liberar **8080** so para redes necessarias.
- Confirme com infra que o **IP do servidor novo** pode acessar:
  - MariaDB (`MARIADB_HOST:3306`) — GRANT / whitelist;
  - Oracle (`ORACLE_HOST:1521`);
  - Wasabi (HTTPS), se habilitado.
- Homolog antiga e servidor novo no **mesmo** `DB_REDGED` compartilham dados: evite testes destrutivos sem alinhamento.

---

## 3. O que copiar / o que nao copiar

| Copiar | Nao copiar |
|--------|------------|
| `backend/` (codigo) | `/opt/redged/venv` |
| `frontend/dist/` | `/var/log/redged/` |
| `deploy/`, `docs/`, `agent/` | Dump do MariaDB |
| `/opt/oracle/instantclient` (tar aparte) | |
| `.env` (arquivo separado, chmod 600) | |

**Media** (`/var/lib/redged/media`): opcional. O acervo principal costuma estar no Wasabi/Swift + DB. So copie se precisar dos PDFs digitais **locais** daquela maquina.

**Node.js:** nao e necessario no Linux de runtime neste fluxo (o `dist` ja esta na homolog).

**Python:** o script de instalacao cria `/opt/redged/venv` e instala `requirements.txt` no destino.

---

## 4. Configuracao de conexao (variaveis)

Referencia de nomes: [backend/.env.example](../backend/.env.example). **Nao cole senhas neste documento.**

Fonte do `.env`: copiar de `/opt/redged/backend/.env` na homolog (via `scp`, sem imprimir em tela compartilhada).

### 4.1 MariaDB — DB_REDGED (mesmo banco remoto)

| Variavel | Funcao |
|----------|--------|
| `REDGED_USE_MARIADB=1` | Ativa MariaDB |
| `MARIADB_HOST` / `MARIADB_PORT` | Host remoto (padrao porta `3306`) |
| `MARIADB_USER` / `MARIADB_PASSWORD` | Credenciais |
| `MARIADB_DATABASE` | Deve ser `DB_REDGED` |
| `MARIADB_SSL` / `MARIADB_SSL_CA` | Se a rede exigir TLS |
| `REDGED_MARIADB_LEGACY_VERSION` | Compatibilidade MariaDB antigo (ex.: `1`) |

No servidor novo **mantenha os mesmos** `MARIADB_*`. Nao rode dump/restore. Prefira `MARIADB_*` a `DATABASE_URL`.

### 4.2 Oracle / Globus

| Variavel | Funcao |
|----------|--------|
| `ORACLE_ENABLED` | `1` para consultar guias no ERP |
| `ORACLE_HOST` / `ORACLE_PORT` | Host e porta (padrao `1521`) |
| `ORACLE_SERVICE` | Service name |
| `ORACLE_USER` / `ORACLE_PASSWORD` | Credenciais |
| `ORACLE_CONNECT_TIMEOUT` | Timeout |
| `ORACLE_USE_TCPS` / wallet | Se usar TCPS/wallet |
| `ORACLE_INSTANT_CLIENT_DIR` | No Linux: `/opt/oracle/instantclient` |
| `REDGED_CONFIG_KEY` | Chave Fernet da integracao |

No boot, `deploy/linux/redged-prestart.sh` roda `migrate` e `redged_set_integration --from-env` quando `ORACLE_ENABLED=1`.

### 4.3 Wasabi (S3-compativel)

| Variavel | Funcao |
|----------|--------|
| `REDGED_WASABI_ENABLED` | `1` para upload ao enviar lote |
| `REDGED_WASABI_ACCESS_KEY_ID` / `SECRET_ACCESS_KEY` | Credenciais |
| `REDGED_WASABI_BUCKET` / `REGION` / `ENDPOINT_URL` | Bucket e endpoint |
| `REDGED_WASABI_KEY_PREFIX` / `LEGACY_PREFIX` | Prefixos |

Detalhes: [FLUXO_ORACLE_WASABI.md](FLUXO_ORACLE_WASABI.md).

### 4.4 Hosts do aplicativo (obrigatorio no servidor novo)

Substitua `NOVO_IP` e o hostname reais:

```env
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,NOVO_IP,HOSTNAME
DJANGO_CSRF_TRUSTED_ORIGINS=http://localhost:8080,http://127.0.0.1:8080,http://NOVO_IP:8080,http://HOSTNAME:8080
DJANGO_DEBUG=0
```

Apoio: [scripts/linux-env-server-snippet.env](../scripts/linux-env-server-snippet.env).

### 4.5 Outros (se ja existirem na homolog)

- Swift legado: `REDGED_SWIFT_*`
- LDAP / login legado
- Agente de posto: `REDGED_AGENT_*` — [IMPLANTACAO_AGENTE_POSTOS.md](IMPLANTACAO_AGENTE_POSTOS.md)

---

## 5. Passo a passo (homolog -> novo Linux)

Nos exemplos, troque:

- `USER` — usuario SSH (ex.: `fabianosf`)
- `HOMOLOG` — `192.168.0.100`
- `NOVO` / `NOVO_IP` — IP ou hostname do Linux novo

### Passo 0 — Preflight de rede (no servidor novo)

```bash
nc -zv MARIADB_HOST 3306
nc -zv ORACLE_HOST 1521
# Se Wasabi habilitado:
curl -I -m 15 "https://ENDPOINT_WASABI/"
```

Resolva firewall/VPN/GRANT antes de instalar.

### Passo 1 — Empacotar na homolog

```bash
# App sem venv e sem .env (mais seguro)
sudo tar -C /opt/redged -czf /tmp/redged-app.tgz \
  --exclude=venv \
  --exclude='backend/.env' \
  --exclude='backend/.env.*' \
  backend frontend/dist docs agent deploy

# Instant Client
sudo tar -C /opt/oracle -czf /tmp/oracle-ic.tgz instantclient

# .env separado (ajuste o dono para o seu USER SSH)
sudo install -m 600 -o USER -g USER \
  /opt/redged/backend/.env /tmp/redged.env.xfer

ls -lh /tmp/redged-app.tgz /tmp/oracle-ic.tgz /tmp/redged.env.xfer
```

Conferencias uteis na homolog:

```bash
test -f /opt/redged/frontend/dist/index.html && echo "dist OK"
test -f /opt/redged/deploy/linux/install-linux-service.sh && echo "install OK"
```

### Passo 2 — Transferir para o servidor novo

Do PC (ponte) ou direto entre servidores, se houver SSH:

```bash
scp USER@HOMOLOG:/tmp/redged-app.tgz   USER@NOVO:/tmp/
scp USER@HOMOLOG:/tmp/oracle-ic.tgz    USER@NOVO:/tmp/
scp USER@HOMOLOG:/tmp/redged.env.xfer  USER@NOVO:/tmp/
```

Na homolog, apos o scp:

```bash
sudo rm -f /tmp/redged.env.xfer
# Opcional: sudo rm -f /tmp/redged-app.tgz /tmp/oracle-ic.tgz
```

No servidor novo:

```bash
chmod 600 /tmp/redged.env.xfer
```

### Passo 3 — Montar pasta de instalacao (servidor novo)

```bash
mkdir -p ~/redged-src
tar -C ~/redged-src -xzf /tmp/redged-app.tgz

# A arvore deve ter backend/, frontend/dist/, deploy/, docs/, agent/
test -f ~/redged-src/frontend/dist/index.html && echo "dist OK"
test -f ~/redged-src/deploy/linux/install-linux-service.sh && echo "install OK"

sudo mkdir -p /opt/oracle
sudo tar -C /opt/oracle -xzf /tmp/oracle-ic.tgz
test -d /opt/oracle/instantclient && echo "oracle OK"

install -m 600 /tmp/redged.env.xfer ~/redged-src/backend/.env
chmod 600 ~/redged-src/backend/.env
```

### Passo 4 — Ajustar hosts no `.env` (servidor novo)

Edite `~/redged-src/backend/.env`:

- `DJANGO_ALLOWED_HOSTS` e `DJANGO_CSRF_TRUSTED_ORIGINS` com **NOVO_IP** / hostname e porta **8080**
- `ORACLE_INSTANT_CLIENT_DIR=/opt/oracle/instantclient`
- Confirme que `MARIADB_*`, `ORACLE_*` e `REDGED_WASABI_*` sao os **mesmos** da homolog

### Passo 5 — Instalar o servico

```bash
cd ~/redged-src
sudo ./deploy/linux/install-linux-service.sh \
  --source "$HOME/redged-src" \
  --oracle-ic /opt/oracle/instantclient \
  --activate
```

O script instala pacotes apt (python3, nginx, tesseract, zbar, libaio, libmysqlclient, SANE…), cria usuario `redged`, copia para `/opt/redged`, cria o venv, configura systemd/nginx e inicia.

Se o `.env` ainda nao estiver em `/opt/redged`:

```bash
sudo install -m 600 -o redged -g redged \
  ~/redged-src/backend/.env /opt/redged/backend/.env
sudo systemctl restart redged
```

### Passo 6 — Subir a aplicacao (iniciar / parar / reiniciar)

Com `--activate` no install, o servico **ja sobe** sozinho. Use os comandos abaixo no dia a dia no **servidor novo** (e na homolog).

**Forma recomendada** (`init.d` — sobe gunicorn + cuida do nginx do site):

```bash
sudo /etc/init.d/redged start      # inicia a aplicacao
sudo /etc/init.d/redged stop       # para a aplicacao
sudo /etc/init.d/redged restart    # reinicia a aplicacao
sudo /etc/init.d/redged status     # mostra se esta no ar
```

**Equivalente com systemd:**

```bash
sudo systemctl start redged
sudo systemctl stop redged
sudo systemctl restart redged
sudo systemctl status redged --no-pager
```

**Nginx** (porta publica **8080**; gunicorn fica so em `127.0.0.1:8000`):

```bash
sudo systemctl start nginx
sudo systemctl stop nginx
sudo systemctl restart nginx
sudo systemctl reload nginx          # apos mudar conf, sem derrubar conexoes
sudo systemctl status nginx --no-pager
```

**Subir os dois apos install ou reboot manual:**

```bash
sudo systemctl start redged nginx
# ou
sudo /etc/init.d/redged start
sudo systemctl start nginx
```

**Habilitar no boot** (se o `--activate` nao tiver sido usado, ou para conferir):

```bash
sudo systemctl enable redged nginx
sudo systemctl is-enabled redged nginx
```

**Se o install foi sem `--activate`**, ative e suba assim:

```bash
sudo ln -sf /etc/nginx/sites-available/redged /etc/nginx/sites-enabled/redged
sudo nginx -t
sudo systemctl enable redged nginx
sudo systemctl start redged nginx
```

**Logs em tempo real:**

```bash
sudo journalctl -u redged -f
sudo tail -f /var/log/redged/error.log
sudo tail -f /var/log/redged/access.log
```

A cada `start`/`restart` do `redged`, o prestart roda `migrate` e aplica a integracao Oracle (`deploy/linux/redged-prestart.sh`).

Acesso no navegador: `http://NOVO_IP:8080`

### Passo 7 — Validacao funcional

1. Login com usuario ja existente no `DB_REDGED`
2. Integracao: teste Oracle (se habilitado)
3. Abrir guia / PDF (Wasabi ou Swift)
4. Auditoria: periodo padrao com eventos (mesmo banco)
5. Logs:

```bash
sudo journalctl -u redged -n 80 --no-pager
sudo tail -n 80 /var/log/redged/error.log
```

`migrate` no prestart **nao recria** dados; so aplica schema pendente no `DB_REDGED` compartilhado.

### Passo 8 — Limpeza segura

```bash
# No servidor novo
shred -u /tmp/redged.env.xfer 2>/dev/null || rm -f /tmp/redged.env.xfer
rm -f /tmp/redged-app.tgz /tmp/oracle-ic.tgz
# Opcional apos validar /opt/redged:
# rm -rf ~/redged-src
```

Mantenha **apenas** `/opt/redged/backend/.env` como fonte de segredos.

### Passo 9 (opcional) — Copiar media local

So se precisar dos arquivos em disco da homolog:

```bash
# Na homolog
sudo tar -C /var/lib/redged -czf /tmp/redged-media.tgz media

# No novo, apos o install
sudo tar -C /var/lib/redged -xzf /tmp/redged-media.tgz
sudo chown -R redged:redged /var/lib/redged/media
```

---

## 6. Resumo rapido — operacao no servidor novo

| Acao | Comando |
|------|---------|
| Iniciar | `sudo /etc/init.d/redged start` |
| Parar | `sudo /etc/init.d/redged stop` |
| Reiniciar | `sudo /etc/init.d/redged restart` |
| Status | `sudo /etc/init.d/redged status` |
| Reiniciar so o nginx | `sudo systemctl restart nginx` |
| Ver logs | `sudo journalctl -u redged -n 80 --no-pager` |
| URL | `http://NOVO_IP:8080` |

Tambem vale: `sudo systemctl restart redged` e `sudo service redged restart`.

---

## 7. Atualizacoes futuras (no servidor ja instalado)

Depois da primeira migracao, para publicar uma versao nova:

1. Atualize a homolog (ou a origem de codigo) e gere de novo o tar **sem** `venv` / `.env`, **com** `frontend/dist`
2. No destino:

```bash
sudo /opt/redged/deploy/linux/update-linux-service.sh --source /home/USER/redged-src
```

Isso nao sobrescreve o `.env` ja presente em `/opt/redged`.

---

## 8. Checklist pos-migracao

- [ ] `http://NOVO_IP:8080` abre a UI
- [ ] Login funciona (mesmo `DB_REDGED`)
- [ ] `/opt/redged/backend/.env` esta `600` e dono `redged`
- [ ] Instant Client em `/opt/oracle/instantclient`
- [ ] Oracle OK (se habilitado)
- [ ] Wasabi OK (se habilitado)
- [ ] Temporarios `/tmp/redged*` removidos
- [ ] `systemctl is-enabled redged nginx` = enabled (se desejar boot automatico)

---

## 9. Problemas comuns

| Sintoma | O que verificar |
|---------|-----------------|
| Pagina nao abre | `sudo /etc/init.d/redged status`; `ss -ltnp \| grep 8080` |
| 502 Bad Gateway | `journalctl -u redged -n 50` |
| DisallowedHost / CSRF | ALLOWED_HOSTS e CSRF com IP **novo** e `:8080` |
| Erro MariaDB | `nc` no host; GRANT do usuario para o **IP novo**; `MARIADB_*` |
| Erro Oracle | `/opt/oracle/instantclient`; `libaio`; TCP 1521 |
| PDF nao abre | Wasabi/Swift no `.env`; rede; prefixo |
| Install exige `frontend/dist` | O tar da homolog deve incluir `frontend/dist` |

---

## 10. Alternativa: empacotar no Windows (nao e o fluxo principal)

Use so se nao houver acesso a `/opt/redged` na homolog.

1. No PC: `cd frontend && npm ci && npm run build`
2. `.\scripts\pack-for-linux.ps1` (gera `redged-deploy.tgz` **sem** `.env` e **sem** `dist`)
3. Envie o tarball **e** o `frontend/dist` + `.env` + Instant Client
4. Monte a arvore e rode `install-linux-service.sh --activate` como na secao 5

O caminho recomendado continua sendo **copiar da homolog**.

---

## 11. O que este guia nao faz

- Dump/restore ou criacao de MariaDB local novo
- Troca de endpoints Oracle/Wasabi (reutiliza o `.env` da homolog)
- Instalacao permanente de Node.js no servidor de aplicacao
