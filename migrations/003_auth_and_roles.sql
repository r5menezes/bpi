-- 003_auth_and_roles.sql — Autenticação local, CSRF e separação de papéis.
--
-- bpi_app  : papel da aplicação web. Só enxerga o workspace do contexto (RLS),
--            não lê app_user/job diretamente e usa funções SECURITY DEFINER
--            para as operações de sistema (login, membros, fila).
-- bpi_worker: papel do worker. Único com BYPASSRLS e acesso à tabela job.
--            Ao executar um job, faz SET LOCAL ROLE bpi_app (workspace_tx).

do $$
begin
  if not exists (select 1 from pg_roles where rolname = 'bpi_worker') then
    create role bpi_worker nologin bypassrls;
  end if;
end
$$;

grant bpi_app to bpi_worker;
grant usage on schema public to bpi_worker;
grant select, insert, update, delete on job to bpi_worker;
grant usage, select on sequence job_id_seq to bpi_worker;
grant select on workspace, blueprint, blueprint_config to bpi_worker;

-- ---------------------------------------------------------------------------
-- Autenticação local (e-mail + senha + sessão)
-- ---------------------------------------------------------------------------
alter table app_user add column if not exists password_hash text;

create table if not exists user_session (
  token_hash  char(64) primary key,
  user_id     uuid not null references app_user(id) on delete cascade,
  csrf_token  text not null,
  created_at  timestamptz not null default now(),
  expires_at  timestamptz not null,
  ip          inet
);
create index if not exists user_session_user on user_session (user_id);
create index if not exists user_session_expiry on user_session (expires_at);

grant select, insert, update, delete on user_session to bpi_app;

-- A aplicação não fala com app_user nem com job diretamente.
revoke all on app_user from bpi_app;
revoke all on job from bpi_app;
revoke all on sequence job_id_seq from bpi_app;

-- Login: devolve o hash apenas para o servidor da aplicação verificar a senha.
create or replace function auth_user(p_email text)
returns table (id uuid, email text, name text, password_hash text)
language sql stable security definer set search_path = public, pg_temp as $$
  select u.id, u.email, u.name, u.password_hash
    from app_user u
   where lower(u.email) = lower(trim(p_email))
$$;

create or replace function set_password(p_email text, p_hash text)
returns boolean
language plpgsql security definer set search_path = public, pg_temp as $$
begin
  update app_user set password_hash = p_hash where lower(email) = lower(trim(p_email));
  return found;
end
$$;

-- Papel do usuário no workspace do contexto (nunca fora dele).
create or replace function member_role(p_email text)
returns table (user_id uuid, role text)
language sql stable security definer set search_path = public, pg_temp as $$
  select m.user_id, m.role
    from membership m join app_user u on u.id = m.user_id
   where m.workspace_id = nullif(current_setting('app.workspace_id', true), '')::uuid
     and lower(u.email) = lower(trim(p_email))
     and m.status = 'ativo'
$$;

create or replace function upsert_user(p_email text, p_name text)
returns uuid
language sql security definer set search_path = public, pg_temp as $$
  insert into app_user (email, name) values (lower(trim(p_email)), p_name)
  on conflict (email) do update set name = excluded.name
  returning id
$$;

-- Fila: a aplicação enfileira sem ganhar acesso de leitura/escrita em job.
create or replace function enqueue_job(
  p_workspace_id uuid,
  p_kind text,
  p_payload jsonb,
  p_run_at timestamptz,
  p_dedupe_key text,
  p_max_attempts int
) returns bigint
language plpgsql security definer set search_path = public, pg_temp as $$
declare
  v_ctx uuid := nullif(current_setting('app.workspace_id', true), '')::uuid;
  v_id bigint;
begin
  if v_ctx is not null and p_workspace_id is not null and v_ctx <> p_workspace_id then
    raise exception 'job para workspace fora do contexto';
  end if;
  insert into job (workspace_id, kind, payload, run_at, dedupe_key, max_attempts)
  values (p_workspace_id, p_kind, p_payload, p_run_at, p_dedupe_key, p_max_attempts)
  on conflict (dedupe_key) do nothing
  returning id into v_id;
  return v_id;
end
$$;

-- Sessão: junta user_session + app_user sem liberar a tabela de usuários.
create or replace function session_lookup(p_token_hash text)
returns table (user_id uuid, email text, name text, csrf_token text, expires_at timestamptz)
language sql stable security definer set search_path = public, pg_temp as $$
  select s.user_id, u.email, u.name, s.csrf_token, s.expires_at
    from user_session s join app_user u on u.id = s.user_id
   where s.token_hash = p_token_hash
$$;

revoke all on function auth_user(text) from public;
revoke all on function set_password(text, text) from public;
revoke all on function member_role(text) from public;
revoke all on function upsert_user(text, text) from public;
revoke all on function enqueue_job(uuid, text, jsonb, timestamptz, text, int) from public;
revoke all on function session_lookup(text) from public;

grant execute on function auth_user(text) to bpi_app;
grant execute on function member_role(text) to bpi_app;
grant execute on function upsert_user(text, text) to bpi_app;
grant execute on function enqueue_job(uuid, text, jsonb, timestamptz, text, int) to bpi_app;
grant execute on function session_lookup(text) to bpi_app;

-- ---------------------------------------------------------------------------
-- Índices de leitura mais frequentes
-- ---------------------------------------------------------------------------
create index if not exists workflow_run_period on workflow_run (workspace_id, period_start desc);
create index if not exists checkin_request_cycle on checkin_request (cycle_id);
create index if not exists checkin_response_request on checkin_response (request_id, received_at desc);
create index if not exists approval_pending on approval_request (workspace_id, requested_at) where status = 'pending';
create index if not exists outbox_queued on outbox_message (status, created_at) where status = 'queued';
create index if not exists audit_workspace_at on audit_log (workspace_id, at desc);
