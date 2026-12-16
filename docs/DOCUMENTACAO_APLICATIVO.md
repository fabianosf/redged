# RedGED — Documentação completa da aplicação

Documento de **referência técnica** do **RedGED** (Grupo Redentor): API REST, fluxos operacionais, integrações, variáveis de ambiente e testes.

**Visão geral, stack, banco de dados, diagrama ER e início rápido:** [README.md](README.md).

**Repositório:** `ged-openrio/redged`  
**Stack:** Django 5 + Django REST Framework (backend), React 18 + Vite (frontend), Tailwind CSS 4, componentes estilo shadcn/ui.

---

## 1. Visão geral

### 1.1 Objetivo

O RedGED permite:

- Organizar o acervo físico-digital (**caixas**, **lotes**, **guias**).
- **Digitalizar** documentos (scanner local ou upload), extrair **código de barras/OCR** e **registrar guias** consultando o **Oracle Globus** (`globus.*`).
- **Conferir** guias por lote, corrigir leituras manuais e **enviar o lote** para a base definitiva de guias (fluxo de 4 passos alinhado ao GED legado).
- **Relatórios** locais e cruzamento com Oracle (guias não digitalizadas).
- **Administração** de usuários, grupos, status e integrações (Oracle, scanner).

O web2py original **não é alterado** por esta pasta; serve como referência e, opcionalmente, fonte de importação de dados.

### 1.2 Modo de operação recomendado

| Componente | Papel |
|------------|--------|
| **MariaDB `DB_REDGED`** (`10.1.1.29`) | Banco principal: cadastros, sessões, documentos digitalizados, configuração cifrada. Estrutura via `migrate` (`REDGED_USE_MARIADB=1`, `MARIADB_DATABASE=DB_REDGED`). |
| **SQLite `backend/db.sqlite3`** | Dev local e testes automatizados; arquivado em produção. |
| **MariaDB `GED_DB`** | Legado; não é mais origem de importação no fluxo atual. |
| **Oracle Globus** | Somente **leitura** — validação e preenchimento de guias, relatórios. |

### 1.3 Arquitetura lógica

```mermaid
flowchart LR
  subgraph client [Navegador]
    UI[React App.jsx]
  end
  subgraph dev [Estacao local]
    Vite[Vite :5173]
    Django[Django :8000]
    NAPS2[eSCL nativo / SANE / NAPS2]
    Tesseract[Tesseract OCR]
    ZBar[pyzbar]
  end
  subgraph data [Dados]
    SQLite[(SQLite)]
    Media[media/lotes/]
  end
  subgraph corp [Corporativo VPN]
    Oracle[(Oracle Globus)]
    MariaDB[(MariaDB GED legado)]
  end
  UI --> Vite
  Vite -->|proxy /api| Django
  Django --> SQLite
  Django --> Media
  Django --> NAPS2
  Django --> Tesseract
  Django --> ZBar
  Django -->|consulta| Oracle
  Django -.->|import opcional| MariaDB
```

**Modelo híbrido de digitalização (Web + Linux):** o navegador **não** acessa TWAIN/USB diretamente. Há duas rotas, exibidas numa lista única (selos `Servidor USB`, `Rede (eSCL)`, `Estacao`):

1. **Servidor** (Django): scanners USB ligados ao servidor (SANE) e multifuncionais de rede (eSCL nativo / sane-airscan / `saned`) via `/api/digitalizacao/...` e `/api/lotes/.../digitalizar[-lote]/`.
2. **Agente local** (`agent/`, `127.0.0.1:8765` no PC do operador): scanners USB/TWAIN/WIA/SANE da estação. O navegador recebe os PDFs do agente e os envia por `POST /api/documentos/`.

---

## 2. Estrutura do projeto

```
redged/
├── README.md                    # Visao geral, stack, ER, execucao
├── DOCUMENTACAO_APLICATIVO.md   # Este documento (referencia tecnica)
├── backend/
│   ├── manage.py
│   ├── ged_project/             # settings, urls raiz, WSGI
│   ├── core/                    # models, views, API, integrações
│   │   ├── models.py
│   │   ├── views.py
│   │   ├── urls.py
│   │   ├── serializers.py
│   │   ├── permissions.py
│   │   ├── guide_registration.py
│   │   ├── digitalization.py
│   │   ├── integrations/oracle_globus.py
│   │   ├── scanner_backends/    # composite, escl_native, sane, naps2, escl_probe, pdf_utils
│   │   └── management/commands/ # CLI redged_*
│   ├── media/                   # PDFs/imagens (backup necessário)
│   ├── vendor/zbar/             # DLLs Windows para código de barras
│   ├── .env.example
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.jsx              # UI monolítica (login, dashboard, telas)
│   │   ├── index.css            # tokens de marca e temas claro/escuro
│   │   ├── components/ui/       # button, card, table, badge, ...
│   │   └── components/magicui/  # efeitos visuais opcionais
│   ├── public/brand/            # logos Grupo Redentor
│   └── vite.config.js           # proxy /api → 127.0.0.1:8000
└── drivers/                     # conf2 (erp.dat), Oracle Instant Client (fora do doc detalhado)
```

---

## 3. Modelo de dados (SQLite)

### 3.1 Entidades principais

| Modelo | Descrição |
|--------|-----------|
| **Caixa** | Localização física (`caixa`, `localidade`, `prateleira`). |
| **Department** | Departamento/setor (`slug`, `nome`, `pode_guia`, `ativo`). Semeados: T.I, Juridico, Saude, Contabil, Operacional (`pode_guia`), RH, Diretoria. |
| **DepartmentMembership** | Vínculo usuário × departamento com papel `leitor`/`editor`/`gestor` (único por par). |
| **AccessLog** | Auditoria simples das alterações de departamentos e vínculos. |
| **Lote** | Agrupamento de documentos (`tipo_de_lote`: Guia_1 / Guia_2 / Documento, `nome_do_lote`, FK caixa, FK `department`; nulo = lote antigo, tratado como Operacional). |
| **Guia** | Cadastro definitivo de guia (campos operacionais + `lote_id`/`status_id` legados como inteiros). |
| **LoteDeGuia** | Guia **dentro de um lote** em conferência (`lote` FK, `status` FK, mesmos campos da guia). |
| **Status** | Nome e cor de destaque para workflow de conferência. |
| **ScanDocument** | Arquivo digitalizado (`FileField` em `media/lotes/{lote_id}/`), OCR, código detectado, vínculo `guia_vinculada` → `LoteDeGuia`. |
| **IntegrationConfig** | Singleton (id=1): Oracle, scanner, hosts eSCL, segredos cifrados. |

### 3.2 Status de processamento do documento (`ScanDocument`)

| Valor | Significado |
|-------|-------------|
| `pending` | Aguardando OCR/processamento |
| `processed` | OCR/código de barras concluído |
| `review` | Revisão manual sugerida |
| `failed` | Falha na leitura |

### 3.3 Status de guia no lote (negócio)

Constantes e papéis em `guide_registration.py` (`SYSTEM_STATUS_NAMES`, `SYSTEM_STATUS_ROLES`):

- **Aguardando conferencia** — conferência incompleta ou dados do Oracle.
- **Registrada** — pronta para **Enviar lote** (campos obrigatórios + PDF quando Wasabi ativo).
- **Concluida** — gravada no cadastro definitivo; ignorada em reenvio do lote.
- **Duplicada** — conflito na base definitiva; ignorada em reenvio.

Campos obrigatórios para registro completo: `guia`, `data_guia`, `nome_motorista`, `placa`, `linha`.

**Tela Status (admin):** `GET /api/status/` devolve `sistema`, `papel`, `guias_em_uso` (contagem em `LoteDeGuia`). Status do sistema não podem ser excluídos nem renomeados; apenas a cor pode mudar. Exclusão de status personalizados só é permitida com `guias_em_uso = 0`.

---

## 4. Autenticação e autorização

### 4.1 Login

- **API:** `POST /api/auth/login/` com JSON `{ "username": "...", "password": "..." }`.
- O campo `username` aceita **login Django** ou **e-mail** (`email__iexact` + retry com username interno).
- Sessão Django + cookie CSRF (`GET /api/auth/csrf/` antes do POST).
- **Frontend:** tela Login em `App.jsx`; campo rotulado “E-mail” envia o valor como `username`.

### 4.2 Modos de autenticação

| Modo | Condição |
|------|----------|
| **Django (padrão dev)** | SQLite + `createsuperuser` ou `redged_set_user_password`. |
| **Legado web2py** | `REDGED_LEGACY_AUTH=1`, MariaDB, `WEB2PY_AUTH_KEY` — valida senha CRYPT do legado. |

Grupos legados sincronizados: **Administradores**, **Digitalizadores**, **Somente Consulta**.

### 4.3 Permissões (`permissions.py`)

| Grupo | Leitura | Escrita (CRUD cadastros) |
|-------|--------|---------------------------|
| Somente Consulta | Sim | Não |
| Digitalizadores | Sim | Sim |
| Administradores | Sim | Sim + usuários/grupos/integração |
| `is_superuser` | Sim | Sim |

Endpoints **usuarios**, **grupos**, **integracao**, **department-memberships**, **access-logs** exigem **Administradores** (ou superuser). Criar/editar/apagar **departments** também.

### 4.3.1 Departamentos e papéis (`departments.py`)

Cada departamento tem a sua área de lotes e documentos. O que cada pessoa faz depende do **papel** no departamento:

| Papel | ler | criar | editar | apagar |
|-------|-----|-------|--------|--------|
| Leitor | Sim | Não | Não | Não |
| Editor | Sim | Sim | Sim | Não |
| Gestor | Sim | Sim | Sim | Sim |

Regras:

- **Administrador do aplicativo** (superuser ou grupo `Administradores`) enxerga e altera tudo e gerencia departamentos e vínculos (painel **Administração › Departamentos**).
- Listagens (`lotes`, `documentos`, `guias-do-lote`, relatórios) mostram só os departamentos em que o usuário tem vínculo; objetos de outro setor retornam 404 e ações fora do papel retornam 403 em português.
- **Guias** (`Guia_1`/`Guia_2`, tabelas `guias`/`guias-do-lote`, CSV e consultas Oracle de guias) exigem departamento com `pode_guia` (só o **Operacional**). Vale no cadastro do lote, no upload/scan e na entrega do PDF (`documentos/{id}/arquivo/`), que é o que o agente local imprime.
- **Excluir departamento**: se tiver lotes ou usuários, ele é **arquivado** (`ativo=false`, somente leitura); só é apagado de verdade se estiver vazio.
- **Compatibilidade com grupos antigos**: usuário **sem nenhum vínculo** continua valendo pelos grupos, dentro do Operacional (`Digitalizadores` = gestor, `Somente Consulta` = leitor). A migração `0011` já cria os vínculos dos usuários existentes e liga os lotes atuais ao Operacional. Assim que o admin atribuir qualquer departamento a um usuário, valem só os vínculos.
- Usuário sem vínculo e sem grupo não acessa as APIs de dados.

### 4.4 Gestão de senha (CLI)

```powershell
cd backend
py -3 manage.py redged_set_user_password USUARIO_OU_EMAIL --password "SENHA"
```

Não versionar senhas em `.env` ou repositório.

---

## 5. Fluxo operacional — Digitalização (4 passos)

Paridade com o GED legado; implementação em `guide_registration.py`, `views.py` e `DigitalizationPanel` no frontend.

```mermaid
sequenceDiagram
  participant Op as Operador
  participant UI as Frontend
  participant API as Django
  participant O as Oracle
  participant DB as SQLite

  Op->>UI: 1 Digitalizar lote ADF ou upload
  UI->>API: POST digitalizar / POST documentos
  API->>DB: ScanDocument pending

  Op->>UI: 2 Processar lote
  UI->>API: POST lotes/id/processar-lote
  loop cada documento
    API->>API: OCR + codigo barras
    API->>O: fetch guia
    API->>DB: LoteDeGuia Registrada ou Aguardando
  end

  Op->>UI: 3 Corrigir manualmente se necessario
  UI->>API: PATCH corrigir-leitura / POST registrar-guia
  API->>O: consulta
  API->>DB: atualiza LoteDeGuia

  Op->>UI: 4 Enviar lote
  UI->>API: POST lotes/id/enviar-lote
  API->>DB: Guia definitiva Concluida / Duplicada
```

### Passo a passo resumido

1. **Digitalizar lote (ADF)** — `POST /api/lotes/{id}/digitalizar-lote/` (NAPS2 split, SANE `--batch` ou eSCL), via **agente local** + upload para scanners `Estacao`, ou upload `POST /api/documentos/`.
2. **Processar lote** — `POST /api/lotes/{id}/processar-lote/` — OCR, código de barras, Oracle; não retorna 500 por um documento inválido (erros no resumo).
3. **Corrigir** — modal **Conferir / registrar guia** (PDF ao lado), `pre-visualizar-registro`, `corrigir-leitura`, `registrar-guia`; conferência em **Conferência de lotes**.
4. **Enviar lote** — `POST /api/lotes/{id}/enviar-lote/` — idempotente para **Concluída**/**Duplicada**; resposta: `enviadas`, `duplicadas`, `pendentes`, `ignoradas`, `erros`.

---

## 6. Interface web (frontend)

### 6.1 Tecnologias

- **Vite** dev server porta **5173**; proxy `/api` → `http://127.0.0.1:8000`.
- **React** (componente único grande `App.jsx` com telas embutidas).
- **Tailwind v4** + tokens em `index.css` (marca `#0099CC`, navy `#0A1F5C`, tema claro/escuro).
- Componentes em `frontend/src/components/ui/` e efeitos em `components/magicui/`.

### 6.2 Seções (`sections` em App.jsx)

| Chave | Menu | API base |
|-------|------|----------|
| `lotes` | Lotes | `/api/lotes/` |
| `digitalizacao` | Digitalização e arquivos | `/api/documentos/` + endpoints de lote |
| `relatorios` | Relatórios | `/api/relatorios/` |
| `guias-do-lote` | Conferência de lotes | `/api/guias-do-lote/` |
| `caixas` | Caixas | `/api/caixas/` |
| `guias` | Guias | `/api/guias/` |
| `status` | Status (admin) | `/api/status/` |
| `departamentos` | Departamentos (admin) | `/api/departments/`, `/api/department-memberships/`, `/api/access-logs/` |
| `usuarios` | Usuários (admin) | `/api/usuarios/` |
| `grupos` | Grupos (admin) | `/api/grupos/` |
| `integracao` | Integração (admin) | `/api/integracao/` |

Navegação agrupada visualmente: **Operação**, **Análise**, **Administração** (`navGroups`).

### 6.3 Funcionalidades por tela

- **Login** — sessão, toggle tema claro/escuro.
- **Listas (DataTable)** — busca, CRUD modal, badges de status, skeleton/empty state.
- **Digitalização** — passos 1–4, scanner, upload, cards por documento, modal PDF+formulário.
- **Relatórios** — KPIs com filtro de período, gráfico de tendência, pendências acionáveis, comparativo vs período anterior, export CSV, consultas Oracle.
- **Integração** — Oracle TCPS/wallet, scanners (auto/eSCL/SANE/NAPS2), hosts eSCL, diagnóstico de descoberta e pareamento do agente local.

---

## 7. API REST (prefixo `/api/`)

Todas as rotas abaixo exigem usuário autenticado (sessão), salvo onde indicado.

### 7.1 Autenticação

| Método | Rota | Descrição |
|--------|------|-----------|
| GET | `auth/csrf/` | Token CSRF |
| POST | `auth/login/` | Login |
| POST | `auth/logout/` | Logout |
| GET | `auth/me/` | Usuário atual e grupos |
| GET | `me/departments/` | Departamentos, papéis e ações permitidas do usuário (`is_admin`, `pode_guia`, `pode_escrever`) |

### 7.2 CRUD (ViewSets DRF)

Recursos: `caixas`, `lotes`, `guias`, `guias-do-lote`, `documentos`, `status`, `usuarios`, `grupos`, `departments`, `department-memberships`, `access-logs` (somente leitura).

`GET lotes/?department=<id>` filtra por departamento. `DELETE departments/{id}/` arquiva se houver lotes/usuários (resposta 200 com `arquivado: true`) ou apaga (204) se vazio.

Métodos padrão: `GET`, `POST`, `GET/{id}`, `PUT/PATCH/{id}`, `DELETE/{id}`.

**Filtros úteis:**

- `GET guias/?q=&guia=&matricula=&motorista=&carro=&data_inicial=&data_final=`
- `GET guias-do-lote/?q=&lote_id=&status_id=`
- `GET documentos/?lote_id=`

### 7.3 Documentos (ações customizadas)

| Método | Rota | Descrição |
|--------|------|-----------|
| GET | `documentos/{id}/arquivo/` | Stream PDF/imagem (`X-Frame-Options: SAMEORIGIN` para iframe) |
| POST | `documentos/{id}/processar-ocr/` | OCR + código de barras |
| GET | `documentos/{id}/pre-visualizar-registro/?guia=` | Preview Oracle + campos faltantes |
| PATCH | `documentos/{id}/corrigir-leitura/` | Corrige número da guia no documento |
| POST | `documentos/{id}/registrar-guia/` | Registra/atualiza `LoteDeGuia` via Oracle |
| POST | `documentos/{id}/vincular-guia/` | Atalho legado |

### 7.4 Lotes e digitalização

| Método | Rota | Descrição |
|--------|------|-----------|
| GET | `digitalizacao/scanners/?deep=0|1&mdns=0|1` | Lista scanners |
| GET | `digitalizacao/ocr-status/` | Tesseract/ZBar disponíveis |
| POST | `digitalizacao/escl-hosts/` | Adiciona host MFP rápido |
| POST | `lotes/{id}/digitalizar/` | Uma página |
| POST | `lotes/{id}/digitalizar-lote/` | Lote ADF |
| POST | `lotes/{id}/processar-lote/` | Processamento em lote |
| POST | `lotes/{id}/enviar-lote/` | Envio definitivo |

### 7.5 Relatórios e Oracle

| Método | Rota | Descrição |
|--------|------|-----------|
| GET | `relatorios/?periodo_dias=7\|14\|30\|90&data_inicial=&data_final=` | Painel: `totais` (+ `totais.periodo`), `serie_diaria`, `pendencias`, `comparativo`, `filtro`; admin recebe `resumo_admin` |
| GET | `relatorios/guias.csv` | Export CSV |
| GET | `relatorios/guias-nao-digitalizadas/?data_inicial=&empresa=` | Cruzamento viagem |
| GET | `relatorios/guias-nao-digitalizadas-arrec/?data=&local=` | Cruzamento arrecadação |
| GET | `oracle/guias/?guia=` | Lookup Oracle |

**Nomes na tela (operadores):** a explicação completa fica em *Relatórios → Como ler os números*. Resumo dos indicadores de período:

| Campo JSON | Rótulo na UI | Significado |
|------------|--------------|-------------|
| `guias_em_lotes` | Guias em lotes | Guias em conferência cuja data cai no intervalo De/Até |
| `arquivos_digitalizados` | PDFs (pela data da guia) | Scans contados pela data da guia vinculada |
| `arquivos_digitalizados_scan` | PDFs (pelo dia da digitalização) | Scans contados pelo dia de entrada no sistema |

Demais blocos (`lotes`, cobertura PDF, pendências): panorama geral do departamento, sem o filtro de datas. Na UI, administradores alternam o gráfico entre **lotes e digitalização** (conferência) e **guias na base final** (cadastro definitivo).

`documentos_por_status` (card *Leitura automática*): mesmo critério de **dia do escaneamento** (`created_at` no intervalo). `guias_por_status`: **data da guia** (fallback cadastro). `serie_diaria` semanal se `dias>90`; cache ~45s. Migrações `0022` / `0023`.

| GET | `oracle/guias/buscar/?guia=&data_inicial=&data_final=&linha=&matricula=&motorista=&carro=` | Busca de guias no Oracle (tela Guias), com situacao no RedGED |

#### Checklist de aceite — Relatórios (go-live)

1. Login operador e admin; permissão de leitura no módulo `relatorios`.
2. Atalhos 14d e 30d: painel carrega sem erro 500.
3. De/Até custom (7 dias) com **Aplicar datas**: KPIs e gráfico coerentes.
4. Intervalo &gt;90 dias: gráfico semanal.
5. Dois totais de arquivo: data da guia ≠ dia do escaneamento (valores podem diverir).
6. Pendências **Resolver** abre a tela correta.
7. Admin: alternar **Lotes e digitalização** / **Guias na base final**.
8. Com Oracle integrado: consulta viagem/arrecadação responde.
9. **Exportar guias CSV** baixa planilha do departamento (sem filtro de datas da tela).
10. Ctrl+F5 no navegador após deploy (`frontend/dist`).

### 7.6 Integração (Administradores)

| Método | Rota | Descrição |
|--------|------|-----------|
| GET | `integracao/status/` | Oracle configurado/conectado |
| PUT | `integracao/oracle/` | Salva Oracle (senha cifrada) |
| POST | `integracao/oracle/test/` | Teste de conexão |
| GET/PUT | `integracao/scanner/` | Backend scanner, NAPS2, eSCL |

---

## 8. Integrações externas

### 8.1 Oracle Globus

- Módulo: `core/integrations/oracle_globus.py`.
- Pool de conexões com assinatura de configuração (evita reutilizar pool após mudança de credenciais).
- Senha pode vir de `.env` ou `IntegrationConfig` cifrada com `REDGED_CONFIG_KEY` (`redged_set_integration`).
- **VPN/rede interna** necessária para host `10.x`.

### 8.2 Scanner

`REDGED_SCANNER_BACKEND=auto` (padrão) usa o **`CompositeScannerBackend`**, que agrega e remove duplicatas (prioridade eSCL > SANE > NAPS2):

| Backend | Protocolos | SO | Ferramenta |
|---------|------------|----|------------|
| `escl` (nativo) | eSCL/AirScan/Mopria: mesa, ADF, duplex, PDF/JPEG | Linux/Windows | Python puro (HTTP + `zeroconf`) |
| `sane` | USB, sane-airscan (eSCL/WSD), `saned` (`net:`), drivers do fabricante | Linux | `scanimage` (lote ADF: `--batch --source ADF`) |
| `naps2` | TWAIN, WIA, eSCL | Windows | NAPS2.Console |

- **IDs:** `sane:<nome>`, `escl:<url>`, `twain|Nome`/`wia|Nome` (NAPS2). IDs antigos sem prefixo continuam válidos. `REDGED_SCANNER_BACKENDS=sane,escl` define os membros do `auto`; `REDGED_SCANNER_BACKEND=sane|escl|naps2` força um só.
- **Resposta de `GET /api/digitalizacao/scanners/`:** por dispositivo `source` (`local|network`), `location` (`server_usb|network|workstation`), `capabilities` (ADF, duplex, resoluções), `connected` (`true|null`, só na busca local do Windows); no topo `discovery`, `warnings`, `capabilities.members` e `agent` (`url`, `download_url`, `enabled`).
- **Verificação de presença (Windows):** o TWAIN lista o *driver* instalado mesmo sem o equipamento ligado. Na busca local (`list_scanners(local_only=True)`, usada pelo servidor e pelo agente) o backend cruza a lista TWAIN com o WIA e com o Plug and Play (`Win32_PnPEntity`, classe `Image`, etapa `pnp_presence`): driver sem hardware correspondente sai da lista e vira o aviso “Drivers TWAIN instalados (...), mas nenhum scanner esta conectado a este computador”. Com hardware presente mas nome diferente, o dispositivo fica com `connected: null` (“conexao nao confirmada” na UI). Se a sonda PnP falhar, a lista do driver é mantida.
- **Tela Digitalizar:** a busca consulta em paralelo o agente deste PC e o servidor; quando nenhuma fonte devolve dispositivo, mostra “Nenhum scanner ou dispositivo de digitalizacao foi encontrado” com o detalhe por fonte (agente offline/ativo sem scanner, servidor sem scanner ou indisponível) e os avisos de cada uma.
- **Descoberta automatica (LAN):** `REDGED_SCANNER_AUTO_DISCOVERY=1` liga mDNS + varredura leve da sub-rede ao listar scanners (UI envia `?auto=1`; botao **Atualizar scanners** usa `?refresh=1`). Cache: `REDGED_SCANNER_DISCOVERY_CACHE_SEC` (padrao 90 s). Modo corporativo: `AUTO_DISCOVERY=0` e cadastro manual de IPs.
- **Desempenho da busca:** varredura de sub-rede paralela com pre-checagem TCP e orcamento `REDGED_SCANNER_DISCOVERY_BUDGET_SEC` (padrao 20 s); mDNS e sub-rede rodam juntos; uma varredura por vez (single-flight); NAPS2 nao repete a varredura quando o eSCL nativo esta ativo. Na UI: fase rapida local (`?local=1`), depois rede, timeout de 45 s e **Cancelar busca**.
- **Descoberta de rede (detalhe):** IPs/hostnames (`REDGED_ESCL_NETWORK_HOSTS`), URLs manuais, mDNS `_uscan._tcp`/`_uscans._tcp`/`_scanner._tcp`, sonda `/24` (`REDGED_ESCL_PROBE_MAX_HOSTS`). Sonda eSCL segue redirects HTTP→HTTPS e caminhos HP comuns.
- **Homologacao exemplo HP `10.1.5.20`:** servidor/PC na mesma VLAN; `.env` com `REDGED_SCANNER_AUTO_DISCOVERY=1`; `redged_list_scanners --verbose` deve listar etapas `escl_mdns` e `escl_probe_subnet`; se o firmware nao expuser eSCL, cadastrar IP ou URL em Integracao e habilitar scan em rede no painel HP (EWS).
- **Lote ADF no Linux:** SANE (`scanimage --batch`, uma imagem por folha → PDF por folha via Pillow) ou eSCL (`ScanJobs` + `NextDocument` até 404). Fonte `feeder|duplex|glass` e DPI (75–1200).

**Servidor Linux:** `sudo ./scripts/linux-setup.sh` instala `sane-utils sane-airscan libsane-extra avahi-daemon avahi-utils tesseract-ocr(-por/-eng) libzbar0 img2pdf`, adiciona o usuário de serviço aos grupos `scanner`/`lp`, recarrega regras `udev` e habilita o avahi (opcional `--saned` para compartilhar scanners USB do host). Firewall: servidor→MFP HTTP 80/443 e 9100; mDNS UDP 5353 (não atravessa roteadores); `saned` TCP 6566 só para a LAN.

**Agente local (`agent/`):** `redged_scan_agent.py` (servidor HTTP em biblioteca padrão), instaladores `install-windows.ps1` (Tarefa Agendada) e `install-linux.sh` (systemd de usuário) e `redged-scan-agent.service`. Rotas: `GET /health` (sem token), `GET /devices`, `POST /scan`, `POST /scan-batch` (PDFs em base64). Segurança: loopback apenas, CORS por `AGENT_ALLOWED_ORIGINS`, validação de `Host`, preflight Private Network Access, token Bearer de pareamento (guardado só no navegador do operador), uma digitalização por vez. Config: `~/.redged-agent/agent.env` (`AGENT_ALLOWED_ORIGINS`, `AGENT_PORT`, `REDGED_ESCL_NETWORK_HOSTS`, `REDGED_NAPS2_CONSOLE`).

**Limites:** “qualquer dispositivo” = eSCL/AirScan/Mopria, WSD (via sane-airscan), SANE no Linux e TWAIN/WIA via agente; USB de PC do operador **exige** o agente; o servidor precisa alcançar o IP do MFP; ADF depende do que o equipamento anuncia.

Diagnóstico: `python manage.py redged_list_scanners --verbose` (mostra backend, membros e etapas de descoberta).

### 8.3 OCR e código de barras

- **Tesseract** — `REDGED_TESSERACT_CMD`, idiomas `por` + `eng`; `redged_check_ocr`.
- **pyzbar** — Windows: `backend/vendor/zbar/` + VC++ 2013 x64; `redged_check_barcodes`.

### 8.4 Importação legado

| Comando | Função |
|---------|--------|
| `redged_import_ged_data` | MariaDB → SQLite (caixas, lotes, guias, status) |
| `redged_import_drivers_config` | `drivers/conf2` → Oracle/scanner |
| `redged_import_legacy_config` | Parâmetros web2py |
| `redged_bootstrap_legacy_auth` | Grupos legado + auth |

---

## 9. Comandos de management (CLI)

| Comando | Uso |
|---------|-----|
| `redged_set_user_password` | Define senha de usuário/e-mail |
| `redged_set_integration` | Gera chave Fernet / grava Oracle do `.env` |
| `redged_list_scanners` | Lista dispositivos |
| `redged_check_ocr` | Valida Tesseract |
| `redged_check_barcodes` | Valida pyzbar/ZBar |
| `redged_import_ged_data` | Importação GED_DB |
| `redged_import_drivers_config` | Import erp.dat |
| `redged_inspect_drivers_config` | Inspeciona drivers |
| `redged_import_legacy_config` | Config legado |
| `redged_bootstrap_legacy_auth` | Auth legado |
| `redged_sync_legacy_groups` | Sincroniza grupos |

---

## 10. Configuração (`backend/.env`)

Copie `.env.example` → `.env`. Principais variáveis:

- **Django:** `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS`
- **Banco:** `REDGED_USE_MARIADB`, `MARIADB_*`, `DATABASE_URL`
- **Legado:** `REDGED_LEGACY_AUTH`, `WEB2PY_AUTH_KEY`
- **Cifra:** `REDGED_CONFIG_KEY`
- **Oracle:** `ORACLE_*`, `ORACLE_INSTANT_CLIENT_DIR`
- **Scanner/OCR:** `REDGED_SCANNER_BACKEND`, `REDGED_NAPS2_*`, `REDGED_ESCL_*`, `REDGED_TESSERACT_CMD`, `REDGED_ZBAR_DLL_DIR`

**Nunca** commitar `.env` com senhas reais.

---

## 11. Execução em desenvolvimento

### Requisitos

- Python 3.10+
- Node.js 20+
- (Windows) NAPS2 + drivers TWAIN/WIA; Tesseract; VC++ 2013 para ZBar
- (Opcional) VPN para Oracle/MariaDB corporativos

### Backend

```powershell
cd backend
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
py -3 manage.py migrate
py -3 manage.py runserver 127.0.0.1:8000
```

### Frontend

```powershell
cd frontend
npm install
npm run dev
```

Acesse **http://127.0.0.1:5173**. Build produção: `npm run build` → arquivos em `frontend/dist/`.

### Parar serviços (Windows)

Encerrar processos nas portas **8000** e **5173** (Task Manager ou `Get-NetTCPConnection` + `Stop-Process`).

---

## 12. Testes

```powershell
cd backend
py -3 manage.py test core
```

Suite em `core/tests.py` e `core/test_scanner_backends.py` (Oracle, processar-lote, enviar-lote, arquivo PDF, permissões, etc.). Alguns testes podem falhar em ambiente Windows (arquivos temporários bloqueados) ou sem dados de importação específicos.

---

## 13. Segurança e backup

- Arquivos digitalizados: `backend/media/` — incluir em **backup**; limite **50 MB** por upload.
- Sessões Django; CSRF em mutações.
- Senhas Oracle na API de integração **não** são devolvidas após gravação.
- PDF no modal: `X-Frame-Options: SAMEORIGIN` + content-type adequado.

---

## 14. Limitações conhecidas

- **Wasabi (S3):** upload opcional ao **Enviar lote** (`REDGED_WASABI_*` no `.env`); preview/OCR usam `media/` local. Swift do web2py legado permanece no código antigo.
- Arquivos físicos do servidor web2py **não** copiados automaticamente na importação (só metadados/caminhos).
- Scanner USB de **PC de operador** exige o **agente local** (ou upload manual); scanner USB do servidor e MFP de rede funcionam direto pelo backend.
- Produção Linux: SANE + eSCL nativo + systemd; sem validação com hardware real neste repositório (testes usam eSCL/`scanimage` simulados).

---

## 15. Identidade visual

- Marca: primary `#0099CC`, navy `#0A1F5C`.
- Fontes: Inter (UI), Plus Jakarta Sans (títulos).
- Temas claro/escuro via classe `dark` no `<html>`; preferência em `localStorage` (`redged-theme`).
- Logos em `frontend/public/brand/`.

---

## 16. Referências rápidas

| Necessidade | Onde ler |
|-------------|----------|
| Setup e digitalização | [README.md](README.md) |
| Modelos e regras de guia | `backend/core/models.py`, `guide_registration.py` |
| Rotas API | `backend/core/urls.py` |
| Permissões | `backend/core/permissions.py` |
| UI e fluxos | `frontend/src/App.jsx` |
| Variáveis de ambiente | `backend/.env.example` |

---

*Documento gerado para o estado atual do RedGED no repositório `ged-openrio/redged`. Atualize este arquivo quando houver mudanças estruturais na API ou nos fluxos operacionais.*
