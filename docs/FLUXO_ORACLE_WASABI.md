# Fluxo Oracle/Globus e Wasabi (RedGED)

Guia para operadores e administradores do **RedGED novo** (Django).

## Resumo

1. **Digitalizar** ou **enviar PDF** no lote.
2. **Processar** (OCR) e **registrar guia** — consulta **Oracle/Globus** e preenche motorista, placa, linha, data.
3. Guia **Registrada** = dados completos e (modo automático) guia encontrada no Oracle.
4. **Enviar lote** — grava na tabela definitiva e, se Wasabi estiver ligado, envia o **PDF** para o bucket.

O Wasabi **não** dispara sozinho quando o Oracle responde; o passo manual é **Enviar lote** (equivalente ao storage do GED legado).

## Detalhes

### Situação de cada documento (tela Digitalização)

Cada cartão mostra **uma situação** e **uma ação principal**, na ordem de digitalização (Guia 1, Guia 2, Guia 3...). A faixa acima da lista resume: prontas, precisam de ação, falhas.

| Situação | Cor | Significado | Ação principal |
|---|---|---|---|
| Pronta para enviar | verde | Oracle confirmou e todos os campos estão preenchidos (motorista, placa, linha, data) | nenhuma; usar **Enviar lote** |
| Enviada ao banco | azul | Já gravada na base definitiva | nenhuma |
| Lendo documento | cinza | OCR ainda não rodou | Executar OCR |
| Não foi possível ler | vermelho | Falha no OCR/arquivo | Executar OCR |
| Número não encontrado | amarelo | OCR não achou o número | digitar e Registrar guia |
| Número com letras ou tamanho errado | amarelo | O número deve ter 8 a 12 dígitos (ex.: `3026129874-guia3`) | **Usar sugestão e registrar** |
| Falta registrar | amarelo | Número válido, ainda sem consulta ao Oracle | Registrar guia |
| Oracle fora do ar / desligado | amarelo | Consulta não foi possível | Tentar novamente / Corrigir manualmente |
| Guia não encontrada no Oracle | amarelo | O número não existe no Oracle | corrigir o número ou Corrigir manualmente |
| Faltam dados | amarelo | Oracle respondeu, mas faltam campos (listados) | Corrigir manualmente |
| Já existe no banco | vermelho | Guia duplicada | Conferência de lotes |
| Falha ao enviar | vermelho | Erro no Enviar lote (ex.: Wasabi, arquivo local) | Enviar lote novamente |

**Tentar novamente pendentes** (botão acima da lista) consulta o Oracle de novo para todas as guias em *Aguardando conferência* do lote (`POST /api/lotes/<id>/processar-lote/?reprocessar=1`).

### Registrada vs Aguardando conferência

Campos obrigatórios: número da guia, data, nome do motorista, placa, linha.

- **Registrada:** pronta para **Enviar lote**.
- **Aguardando conferência:** corrigir manualmente ou conferir Oracle/OCR e registrar de novo.

### Enviar lote

- Só guias **Registradas** e completas.
- Duplicata (número já em `Guia`) → status **Duplicada**, sem novo upload.
- Cada guia precisa de um **PDF vinculado** (`ScanDocument` com `guia_vinculada`).
- Com `REDGED_WASABI_ENABLED=1`: upload do PDF; `Guia.arquivo` guarda a chave no bucket (ex.: `{lote_id}/nome.pdf`).

Preview e impressão continuam usando o arquivo **local** em `media/`.

### Consultar o PDF de uma guia (tela Guias → Base definitiva)

- **Visualizar** abre o PDF ao lado dos dados da guia, com **Baixar documento** e **Abrir em nova aba**.
- Marque guias (ou **Selecionar tudo** na página) e use **Juntar PDFs** para gerar um único documento (até 100 guias; equivale ao botão Enviar do GED antigo). Guias sem PDF são ignoradas e o total aparece no rodapé.
- Origem do arquivo, nesta ordem: arquivo local da digitalização → **Wasabi** (chave em `Guia.arquivo`). Swift não faz parte da operação atual.

### Configuração Wasabi

Variáveis em `backend/.env` — ver `backend/.env.example` (`REDGED_WASABI_*`).

Status no app (administradores): **Integração → Status** (`wasabi.enabled`, `wasabi.configured`, `wasabi.reachable`).

### Confirmação (admin)

Sem acesso ao painel Wasabi, administradores podem validar envios em **Integração**:

1. **Testar Wasabi** — confere credenciais, região e se o **bucket** responde (`head_bucket`). O card Status mostra **Bucket acessível: sim/não**.
2. **Wasabi — Verificar envio** — informe o **número da guia** já gravada na base definitiva (`Guia`). O sistema consulta a chave em `Guia.arquivo` no bucket (`head_object`) e exibe chave, tamanho e data, ou erro se a guia não existir / não tiver chave Wasabi / objeto ausente.

API (somente grupo Administradores): `POST /api/integracao/wasabi/test/`, `GET /api/integracao/wasabi/verificar/?guia=<codigo>`.
