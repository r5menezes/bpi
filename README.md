# BPI — Agentes operacionais para PMEs

Blueprints de agentes com **supervisão humana** e **evidência por padrão**: o agente coleta, organiza,
calcula (em código) e redige; nada sai para ninguém antes da aprovação do gestor.

![Painel semanal (dados de demonstração)](docs/painel-demo.png)

## Status (S1–2)

| Item | Situação |
|---|---|
| Núcleo multi-tenant: workspaces, papéis (admin/gestor/operador/visualizador), configuração versionada | ✅ |
| Isolamento por workspace com RLS (Postgres) | ✅ testado |
| Fila de jobs no Postgres (`SKIP LOCKED`, retry exponencial, DLQ, recuperação de travados) | ✅ testado |
| Aprovação obrigatória, auditoria imutável (privilégio + gatilho), evidência com hash, outbox | ✅ testado |
| Blueprint 3.1 Relatório semanal: pedido → lembrete → resposta pelo link → compilação em ordem fixa → aprovação → painel com histórico | ✅ testado |
| Prazo (`deadline_at`) + carência para respostas atrasadas (padrão: até domingo 23:59, `late_until_*`); compila no fim da carência; aprovação antes de `deliver_at` agenda a publicação, depois publica na hora | ✅ testado |
| Devolver para correção: comentário obrigatório, escolha de quem corrige, reabertura com prazo (`revision_hours`, padrão 24h), recompilação ao corrigirem todos ou no prazo, nova versão do artefato | ✅ testado |
| Login local (e-mail + senha argon2, sessão HttpOnly, CSRF), limite de tentativas por e-mail/IP (15 min, contagem atômica; sucesso zera o e-mail, não o IP) e checagem de vínculo com o workspace | ✅ |
| Painel e aprovações exigem login + vínculo; navegação sem sessão volta ao login com `next` | ✅ testado |
| Papéis de banco separados: `bpi_app` (RLS) e `bpi_worker` (BYPASSRLS, só fila) | ✅ |
| Versão executiva | ⚙️ regras por padrão; Ollama opcional (mesmo schema), chamado fora de transação |
| Despachante do outbox com conectores por canal (`BPI_CHANNELS`); e-mail via SMTP (Mailpit em dev); retry com backoff, expiração, entrega pelo menos uma vez | ✅ testado |
| E-mail de publicação leva o painel (resumo executivo, decisões, lacunas, relatório da equipe) | ✅ testado |
| Book (entrega final): achados com fonte, histórico e fluxo; vai anexo, abre sem login | ✅ testado |
| Um lembrete ao gestor se a aprovação ficar pendente (padrão: 14:00 do dia da entrega) | ✅ testado |
| Conectores de chat (WhatsApp, Slack, Teams...) | ⏳ interface pronta; falta implementar cada conector |
| 3.3 Contratos e pagamentos | ✅ implementado e testado |
| 3.5 Campanha | ✅ implementado e testado |
| 3.4 Coleções · 3.2 Visão consolidada dos books para a diretoria · Grant Radar | ⏳ roadmap |
| Chat interno como porta de entrada | ⏭ próxima sprint; desenho em `docs/gestao/mvp-chat.md` |

## Rodar localmente

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
docker compose up -d                      # Postgres 16 + pgvector
cp .env.example .env && export $(grep -v '^#' .env | xargs)
python -m bpi.migrate
python scripts/seed_demo.py               # workspace demo + senha do gestor
uvicorn bpi.web.app:app --reload          # http://localhost:8000/login
python -m bpi.worker                      # outro terminal: agendador + jobs + despacho do outbox
```

O seed imprime o workspace e a senha (`BPI_DEMO_PASSWORD`, padrão `demo1234`). Para criar
usuários reais:

```bash
python scripts/create_user.py luiza@exemplo.com.br "Luiza" --workspace "Empresa Demo" --role gestor
python scripts/set_password.py luiza@exemplo.com.br       # trocar a senha depois
```

Testes (usam um banco **descartável** terminado em `_test`; o schema é recriado a cada teste):

```bash
BPI_TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/bpi_test pytest -q
```

## Papéis de banco

| Papel | Para quê | Acesso |
|---|---|---|
| Dono das tabelas / superuser | migrações, seed, scripts administrativos | tudo |
| `bpi_app` | dentro de `workspace_tx`, em toda transação de negócio | só o workspace do contexto (RLS); **sem** `app_user`/`job` diretos |
| `bpi_worker` | processo `python -m bpi.worker` | `BYPASSRLS` + fila `job`; cada job roda com `SET LOCAL ROLE bpi_app` |

`BYPASSRLS` é atributo de papel e **não** é herdado por membership. Em produção, torne o
próprio `bpi_worker` um login (ou crie um login com `BYPASSRLS` e `SET ROLE bpi_worker`):

```sql
alter role bpi_worker login password '...';
```

Aponte `BPI_WORKER_DATABASE_URL` para esse login. A aplicação web pode usar o dono das
tabelas em desenvolvimento; em produção, um login membro de `bpi_app` (o `SET LOCAL ROLE`
garante o RLS de qualquer forma). Migrações, seed e scripts administrativos usam o dono.

## Canais de saída (e-mail, chat e outras ferramentas)

Tudo que sai passa pelo `outbox_message` com um **canal** (`email`, `whatsapp`, `slack`, `teams`...).
O despachante (no worker) entrega cada canal pelo **conector** configurado:

```bash
export BPI_CHANNELS="email=smtp"           # canal=conector, separados por vírgula
```

- Conectores prontos: `smtp` (e-mail) e `console` (só log, para desenvolvimento).
- Canal sem conector não é enviado; a mensagem espera e expira em `BPI_OUTBOX_MAX_AGE_HOURS` (72h).
- Canal novo: implemente `send(OutboundMessage) -> id | None` (veja `src/bpi/channels/`) e registre
  com `register_connector("nome", fábrica)`. Levante `PermanentError` para falhas definitivas.
- O participante com canal `web` recebe o pedido por e-mail; os demais, pelo próprio canal.

Desenvolvimento com [Mailpit](https://mailpit.axllent.org/) (nada sai para a internet):

```bash
mailpit --smtp 127.0.0.1:1025 --listen 127.0.0.1:8025   # caixa de entrada em http://127.0.0.1:8025
export BPI_CHANNELS="email=smtp" BPI_SMTP_HOST=127.0.0.1 BPI_SMTP_PORT=1025 BPI_SMTP_TLS=none
```

Produção: qualquer provedor SMTP transacional (Amazon SES, Postmark, Brevo) com `BPI_SMTP_TLS=starttls`
ou `ssl` e domínio com SPF/DKIM/DMARC. Teste de integração: `BPI_MAILPIT_TEST=1 pytest`.

## LLM opcional (Ollama)

```bash
ollama pull qwen2.5:3b
export BPI_LLM_PROVIDER=ollama
export BPI_OLLAMA_MODEL=qwen2.5:3b
```

O LLM **só reescreve o `summary`** da versão executiva. Números, prazos, decisões e lacunas
continuam vindo de `logic.py`. Se o Ollama cair, estourar timeout, devolver JSON inválido ou
introduzir um número (em dígitos ou por extenso) que não estava no resumo original, ou um nome
próprio/sigla fora do resumo/decisões/lacunas, o relatório usa o texto determinístico. A chamada
ao LLM acontece **fora** de transação; se uma resposta chegar ou for corrigida durante a chamada,
o texto do LLM é descartado e vale a versão por regras recalculada.

> Em produção atrás de proxy reverso, o limite por IP precisa do IP real do cliente
> (por exemplo, `ProxyHeadersMiddleware`/`X-Forwarded-For` de um proxy confiável). Caso
> contrário, todos os logins compartilham o IP do proxy e o limite por IP vira global.

## Estrutura

```
migrations/                 SQL versionado (RLS, papéis, auditoria, fila, auth)
src/bpi/core/               auditoria, outbox, fila, workspaces/papéis
src/bpi/blueprints/<bp>/    logic.py (regras puras) + service.py (orquestração com banco)
src/bpi/web/                FastAPI + Jinja + auth local (PT-BR, tema claro/escuro)
src/bpi/llm.py              adapter Ollama com fallback e guarda de números
src/bpi/worker.py           agendador semanal + executor de jobs + despachante
src/bpi/channels/           conectores de saída por canal (smtp, console; chat a seguir)
src/bpi/core/dispatcher.py  despacho do outbox (lote, retry, expiração)
```

## Princípios de implementação

- **Números e prazos em código** (`logic.py`), nunca no LLM.
- **Toda ação externa passa pelo outbox** e por uma `approval_request`.
- **Toda transação de negócio roda em `workspace_tx`** (`SET LOCAL ROLE bpi_app` + `app.workspace_id`).
- O worker lê configurações de todos os workspaces com `bpi_worker`; o trabalho de cada job roda em `workspace_tx`.
- `BPI_DEV_AUTH=1` habilita o atalho `/dev/login` **apenas em desenvolvimento**; com `BPI_ENV=production` a aplicação recusa iniciar.
