# RedGED como serviço do Linux (sem Docker)

Servidor: 192.168.0.100 (Ubuntu 24.04). Acesso dos usuários: `http://192.168.0.100:8080`.

Para **copiar a aplicação de `/opt/redged` (esta homolog) para outro Linux**, reutilizando o mesmo `DB_REDGED` remoto (sem dump), use o passo a passo em [MIGRACAO_LINUX_NOVO_SERVIDOR.md](MIGRACAO_LINUX_NOVO_SERVIDOR.md).

## Comandos do dia a dia

```bash
sudo /etc/init.d/redged start      # inicia gunicorn + nginx
sudo /etc/init.d/redged stop
sudo /etc/init.d/redged restart
sudo /etc/init.d/redged status
```

Também funciona: `sudo systemctl restart redged` e `sudo service redged restart`.
O serviço inicia sozinho no boot (`systemctl is-enabled redged nginx` = enabled).

## Onde fica cada coisa

| Item | Local |
|---|---|
| Código | `/opt/redged` (backend, frontend/dist, docs, agent, deploy) |
| Python | `/opt/redged/venv` |
| Configuração | `/opt/redged/backend/.env` (permissão 600, dono `redged`) |
| Ajustes do serviço (opcional) | `/etc/default/redged` (ex.: `GUNICORN_WORKERS=4`) |
| PDFs digitalizados | `/var/lib/redged/media` |
| Logs | `/var/log/redged/` (`access.log`, `error.log`, `nginx-*.log`) e `journalctl -u redged` |
| Oracle Instant Client | `/opt/oracle/instantclient` |
| Serviço | `/etc/init.d/redged` + `/etc/systemd/system/redged.service` |
| Nginx (porta 8080) | `/etc/nginx/sites-available/redged` |

O gunicorn escuta só em `127.0.0.1:8000`; o nginx publica a porta 8080. A cada início
o serviço roda `migrate` e aplica a integração Oracle (`deploy/linux/redged-prestart.sh`).

## Instalar do zero em outro servidor

1. Copie a pasta do projeto (com `frontend/dist` já gerado: `cd frontend && npm ci && npm run build`) e o `backend/.env`.
2. `sudo ./deploy/linux/install-linux-service.sh --oracle-ic /caminho/instantclient_21_14 --activate`

O script instala os pacotes (nginx, SANE, Tesseract, zbar, libaio, mysqlclient...), cria o
usuário `redged`, o venv e o serviço. Pode ser repetido sem problema; não sobrescreve o `.env`.

## Atualizar uma nova versão

```bash
# no seu PC: gerar o frontend e enviar a pasta do projeto para o servidor
cd frontend && npm run build
# no servidor
sudo /opt/redged/deploy/linux/update-linux-service.sh --source /home/fabianosf/redged
```

Copia o código, instala dependências novas e reinicia.

## Voltar para o Docker (rollback)

```bash
sudo /etc/init.d/redged stop          # libera a porta 8080
cd ~/redged && docker compose start redged
```

O container, a imagem e os volumes do Docker não foram apagados.

## Problemas comuns

- **Página não abre:** `sudo /etc/init.d/redged status` e `tail /var/log/redged/error.log`.
- **502 Bad Gateway:** o gunicorn não subiu; veja `journalctl -u redged -n 50`.
- **Erro ao ler PDF/Oracle:** confira o `.env` e `ls /opt/oracle/instantclient`.
- **Porta 8080 ocupada:** `ss -ltnp | grep 8080` (o container antigo precisa estar parado).
