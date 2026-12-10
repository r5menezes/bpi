-- 001_core.sql — Núcleo multi-tenant: workspaces, usuários, blueprints, execuções,
-- aprovações, artefatos, evidências, auditoria imutável, outbox e fila de jobs.
-- Isolamento por workspace via RLS (current_setting('app.workspace_id')).

-- Papel de aplicação (sem login). A conexão da API/worker faz SET LOCAL ROLE bpi_app
-- dentro de cada transação de workspace, para que o RLS seja sempre aplicado.
do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'bpi_app') then
    create role bpi_app nologin;
  end if;
end
$$;

grant usage on schema public to bpi_app;

create table workspace (
  id              uuid primary key,
  name            text not null,
  timezone        text not null default 'America/Sao_Paulo',
  plan            text not null default 'piloto',
  retention_days  int  not null default 730 check (retention_days > 0),
  created_at      timestamptz not null default now()
);

create table app_user (
  id          uuid primary key default gen_random_uuid(),
  email       text not null unique,
  name        text not null,
  created_at  timestamptz not null default now()
);

create table membership (
  workspace_id  uuid not null references workspace(id) on delete cascade,
  user_id       uuid not null references app_user(id) on delete cascade,
  role          text not null check (role in ('admin', 'gestor', 'operador', 'visualizador')),
  status        text not null default 'ativo' check (status in ('convidado', 'ativo', 'inativo')),
  created_at    timestamptz not null default now(),
  primary key (workspace_id, user_id)
);

create table blueprint (
  id           text primary key,
  name         text not null,
  description  text not null default ''
);

insert into blueprint (id, name, description) values
  ('weekly_report',        'Relatório semanal da equipe', 'Coleta atualizações e entrega o relatório revisado pelo gestor.'),
  ('book',                 'Book da diretoria',           'Consolida as saídas aprovadas dos demais blueprints.'),
  ('deals_payments',       'Contratos e pagamentos',      'Recebíveis com evidência, aging e rascunhos de cobrança.'),
  ('collection_organizer', 'Organizador de coleções',     'Captura, organiza e torna pesquisável o que a empresa coleta.'),
  ('campaign_report',      'Relatório de campanha',       'Consolida métricas semanais dos canais com linhagem.');

create table blueprint_config (
  id               uuid primary key default gen_random_uuid(),
  workspace_id     uuid not null references workspace(id) on delete cascade,
  blueprint_id     text not null references blueprint(id),
  version          int  not null check (version > 0),
  params           jsonb not null default '{}',
  approval_policy  jsonb not null default '{"required": true, "approver_roles": ["admin", "gestor"]}',
  enabled          boolean not null default true,
  created_by       uuid references app_user(id),
  created_at       timestamptz not null default now(),
  unique (workspace_id, blueprint_id, version)
);

create table workflow_run (
  id                   uuid primary key default gen_random_uuid(),
  workspace_id         uuid not null references workspace(id) on delete cascade,
  blueprint_config_id  uuid not null references blueprint_config(id),
  run_number           int  not null,
  trigger              text not null check (trigger in ('schedule', 'manual', 'event')),
  status               text not null check (status in
                         ('collecting', 'awaiting_approval', 'approved', 'published', 'rejected', 'failed', 'cancelled')),
  idempotency_key      text not null,
  period_start         date,
  started_at           timestamptz not null default now(),
  finished_at          timestamptz,
  cost_estimate_brl    numeric(12, 4) not null default 0,
  unique (workspace_id, idempotency_key)
);

create table run_step (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references workspace(id) on delete cascade,
  run_id        uuid not null references workflow_run(id) on delete cascade,
  kind          text not null,
  status        text not null check (status in ('pending', 'running', 'done', 'failed', 'skipped')),
  attempt       int  not null default 1,
  input         jsonb,
  output        jsonb,
  error         text,
  started_at    timestamptz not null default now(),
  finished_at   timestamptz
);

create table approval_request (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references workspace(id) on delete cascade,
  run_id        uuid not null references workflow_run(id) on delete cascade,
  action        text not null,
  payload       jsonb not null,
  status        text not null default 'pending' check (status in ('pending', 'approved', 'rejected')),
  requested_at  timestamptz not null default now(),
  decided_by    uuid references app_user(id),
  decided_at    timestamptz,
  comment       text
);
-- No máximo uma aprovação pendente por ação em cada execução.
create unique index approval_one_pending on approval_request (run_id, action) where status = 'pending';

create table artifact (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references workspace(id) on delete cascade,
  run_id        uuid not null references workflow_run(id) on delete cascade,
  kind          text not null check (kind in ('team_report', 'executive_report', 'csv', 'pdf', 'draft_email')),
  version       int  not null default 1,
  content       jsonb not null,
  storage_ref   text,
  published     boolean not null default false,
  published_at  timestamptz,
  created_at    timestamptz not null default now()
);

create table evidence (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references workspace(id) on delete cascade,
  run_id        uuid references workflow_run(id) on delete cascade,
  source_kind   text not null,
  source_ref    text not null,
  locator       text,
  snippet       text,
  sha256        char(64) not null,
  created_at    timestamptz not null default now()
);

create table audit_log (
  id            bigint generated always as identity primary key,
  workspace_id  uuid not null references workspace(id) on delete cascade,
  actor         text not null,
  action        text not null,
  resource      text not null,
  before        jsonb,
  after         jsonb,
  ip            inet,
  at            timestamptz not null default now()
);

-- Auditoria imutável: UPDATE sempre bloqueado; DELETE só no expurgo controlado
-- (SET LOCAL bpi.allow_purge = 'on'), usado pela rotina de retenção/exclusão de workspace.
create function audit_log_guard() returns trigger
language plpgsql as $$
begin
  if tg_op = 'DELETE' and coalesce(current_setting('bpi.allow_purge', true), '') = 'on' then
    return old;
  end if;
  raise exception 'audit_log é imutável (%).', tg_op;
end
$$;

create trigger audit_log_immutable
  before update or delete on audit_log
  for each row execute function audit_log_guard();

create table outbox_message (
  id            uuid primary key default gen_random_uuid(),
  workspace_id  uuid not null references workspace(id) on delete cascade,
  channel       text not null default 'email' check (channel in ('email', 'whatsapp')),
  recipient     text not null,
  subject       text not null,
  body          text not null,
  status        text not null default 'queued' check (status in ('queued', 'sent', 'failed')),
  related_run   uuid references workflow_run(id) on delete set null,
  created_at    timestamptz not null default now(),
  sent_at       timestamptz
);

-- Fila de jobs no próprio Postgres (FOR UPDATE SKIP LOCKED). Tabela de sistema, sem RLS:
-- o worker reivindica jobs de todos os workspaces e executa cada um dentro do contexto do seu workspace.
create table job (
  id            bigint generated always as identity primary key,
  workspace_id  uuid references workspace(id) on delete cascade,
  kind          text not null,
  payload       jsonb not null default '{}',
  run_at        timestamptz not null default now(),
  status        text not null default 'queued' check (status in ('queued', 'running', 'done', 'dead')),
  attempts      int  not null default 0,
  max_attempts  int  not null default 5,
  locked_at     timestamptz,
  locked_by     text,
  last_error    text,
  dedupe_key    text unique,
  created_at    timestamptz not null default now()
);
create index job_ready on job (run_at, id) where status = 'queued';

-- RLS: toda tabela de workspace só enxerga linhas do workspace do contexto.
alter table workspace enable row level security;
alter table workspace force row level security;
create policy ws_isolation on workspace
  using (id = nullif(current_setting('app.workspace_id', true), '')::uuid)
  with check (id = nullif(current_setting('app.workspace_id', true), '')::uuid);

do $$
declare t text;
begin
  foreach t in array array[
    'membership', 'blueprint_config', 'workflow_run', 'run_step', 'approval_request',
    'artifact', 'evidence', 'audit_log', 'outbox_message'
  ] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format(
      'create policy ws_isolation on %I
         using (workspace_id = nullif(current_setting(''app.workspace_id'', true), '''')::uuid)
         with check (workspace_id = nullif(current_setting(''app.workspace_id'', true), '''')::uuid)', t);
  end loop;
end
$$;

-- Privilégios do papel de aplicação.
grant select, insert, update, delete on
  workspace, membership, blueprint_config, workflow_run, run_step,
  approval_request, artifact, evidence, outbox_message
  to bpi_app;
grant select, insert, update on app_user to bpi_app;
grant select on blueprint to bpi_app;
grant select, insert on audit_log to bpi_app;
grant select, insert on job to bpi_app;
