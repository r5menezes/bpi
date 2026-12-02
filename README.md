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
| Versão executiva | ⚙️ por regras (LLM na S2, mesmo schema) |
| Login (Supabase Auth), envio real de e-mail (outbox → provedor) | ⏳ S2 |
| 3.5 Campanha · 3.3 Contratos e pagamentos · 3.4 Coleções · 3.2 Book da diretoria · Grant Radar | ⏳ roadmap |

## Rodar localmente

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
docker compose up -d                      # Postgres 16 + pgvector
cp .env.example .env && export $(grep -v '^#' .env | xargs)
python -m bpi.migrate
python scripts/seed_demo.py               # workspace demo com 1 semana aprovada + 1 em revisão
uvicorn bpi.web.app:app --reload          # http://localhost:8000
python -m bpi.worker                      # outro terminal: agendador + jobs
```

Testes (usam um banco **descartável**; o schema é recriado a cada teste):

```bash
BPI_TEST_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/bpi_test pytest -q
```

## Estrutura

```
migrations/                 SQL versionado (RLS, papéis, auditoria, fila)
src/bpi/core/               auditoria, outbox, fila, workspaces/papéis
src/bpi/blueprints/<bp>/    logic.py (regras puras) + service.py (orquestração com banco)
src/bpi/web/                FastAPI + templates (PT-BR, tema claro/escuro)
src/bpi/worker.py           agendador semanal + executor de jobs
```

## Princípios de implementação

- **Números e prazos em código** (`logic.py`), nunca no LLM.
- **Toda ação externa passa pelo outbox** e por uma `approval_request`.
- **Toda transação de negócio roda em `workspace_tx`** (`SET LOCAL ROLE bpi_app` + `app.workspace_id`).
- O worker lê configurações de todos os workspaces: em produção use um papel com `BYPASSRLS` só para isso.
- `BPI_DEV_AUTH=1` habilita login por cookie (`/dev/login`) **apenas em desenvolvimento**.
