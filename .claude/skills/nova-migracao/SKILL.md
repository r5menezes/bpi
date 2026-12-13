---
name: nova-migracao
description: Cria uma migração SQL do BPI com RLS, grants e testes corretos. Use ao criar ou alterar tabela, coluna, índice, função ou permissão no Postgres, ou quando pedirem "nova tabela", "mudar o schema", "adicionar coluna".
---

# Nova migração

## Regras (do `AGENTS.md`)

- Arquivo novo em `migrations/NNN_nome.sql`, número seguinte ao último (`ls migrations`).
- Migração já aplicada é **imutável**: errou? crie a próxima. Nunca edite uma antiga.
- `audit_log` é append-only: nada de `update`/`delete` nele, nem para "consertar" histórico.

## Checklist de tabela nova com dados de workspace

Copie o padrão de `migrations/002_weekly_report.sql`:

```sql
create table minha_tabela (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references workspace(id),
  -- ...
  created_at    timestamptz not null default clock_timestamp()   -- sempre timestamptz (UTC)
);

alter table minha_tabela enable row level security;
alter table minha_tabela force row level security;
create policy ws_isolation on minha_tabela
  using      (workspace_id = nullif(current_setting('app.workspace_id', true), '')::uuid)
  with check (workspace_id = nullif(current_setting('app.workspace_id', true), '')::uuid);

grant select, insert, update, delete on minha_tabela to bpi_app;   -- só o necessário
```

- Texto livre de usuário tem `check (length(...) <= N)`.
- O worker (`bpi_worker`) só recebe grant direto se precisar fora de um job (ex.: fila, outbox).
  Dentro do job ele já roda como `bpi_app`.
- Função `security definer`: `set search_path = public`, `revoke all ... from public`, grant só
  para quem precisa, e devolva o mínimo de colunas (veja `checkin_lookup`).

## Validar

1. `python -m bpi.migrate` contra um banco `_test` (ou deixe a suíte recriar o schema).
2. Teste de isolamento: dado do workspace A **não** aparece em `workspace_tx` do workspace B
   (modelo em `tests/test_rls_and_queue.py`).
3. Rode a skill `testar`.
4. No banco da demo (`bpi`), aplique só depois de um **backup com data no nome**
   (`pg_dump -Fc ... -f backups/bpi-antes-NNN-AAAAMMDD-HHMMSS.dump`).
