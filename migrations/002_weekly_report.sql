-- 002_weekly_report.sql — Blueprint 3.1: Relatório semanal da equipe.

create table checkin_cycle (
  id                uuid primary key default gen_random_uuid(),
  workspace_id      uuid not null references workspace(id) on delete cascade,
  run_id            uuid not null unique references workflow_run(id) on delete cascade,
  week_start        date not null check (extract(isodow from week_start) = 1),
  ask_at            timestamptz not null,
  remind_at         timestamptz not null,
  deadline_at       timestamptz not null,
  deliver_at        timestamptz not null,
  questions         jsonb not null,
  workstream_order  jsonb not null default '[]',
  check (ask_at <= remind_at and remind_at <= deadline_at and deadline_at < deliver_at)
);

create table checkin_request (
  id                uuid primary key default gen_random_uuid(),
  workspace_id      uuid not null references workspace(id) on delete cascade,
  cycle_id          uuid not null references checkin_cycle(id) on delete cascade,
  participant_name  text not null,
  contact           text not null,
  channel           text not null check (channel in ('email', 'web', 'whatsapp')),
  workstream        text not null,
  token             text not null unique,
  asked_at          timestamptz,
  reminded_at       timestamptz,
  unique (cycle_id, participant_name)
);

-- Respostas são acumuladas (nunca sobrescritas); a mais recente prevalece na compilação.
create table checkin_response (
  id              uuid primary key default gen_random_uuid(),
  workspace_id    uuid not null references workspace(id) on delete cascade,
  request_id      uuid not null references checkin_request(id) on delete cascade,
  received_at     timestamptz not null,
  channel         text not null check (channel in ('email', 'web', 'whatsapp')),
  answers         jsonb not null,
  text            text not null check (length(text) between 1 and 10000),
  attention_item  text check (attention_item is null or length(attention_item) <= 500),
  created_at      timestamptz not null default clock_timestamp()
);
create index checkin_response_latest on checkin_response (request_id, received_at desc, created_at desc);

do $$
declare t text;
begin
  foreach t in array array['checkin_cycle', 'checkin_request', 'checkin_response'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format(
      'create policy ws_isolation on %I
         using (workspace_id = nullif(current_setting(''app.workspace_id'', true), '''')::uuid)
         with check (workspace_id = nullif(current_setting(''app.workspace_id'', true), '''')::uuid)', t);
  end loop;
end
$$;

grant select, insert, update, delete on checkin_cycle, checkin_request, checkin_response to bpi_app;

-- Link público de check-in: resolve o token para o workspace ANTES de existir contexto de RLS.
-- SECURITY DEFINER com search_path fixo; devolve apenas os identificadores necessários.
create function checkin_lookup(p_token text)
returns table (workspace_id uuid, request_id uuid)
language sql stable security definer set search_path = public as $$
  select r.workspace_id, r.id from checkin_request r where r.token = p_token
$$;

revoke all on function checkin_lookup(text) from public;
grant execute on function checkin_lookup(text) to bpi_app;
