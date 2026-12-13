-- 004_login_throttle_and_home.sql — Limite de tentativas de login e lista de workspaces do usuário.

-- ---------------------------------------------------------------------------
-- Tentativas de login (tabela de sistema, sem RLS, como user_session).
-- Guarda só o necessário para limitar força bruta por e-mail e por IP.
-- ---------------------------------------------------------------------------
create table if not exists login_attempt (
  id       bigint generated always as identity primary key,
  email    text not null,
  ip       inet,
  success  boolean not null,
  at       timestamptz not null default now()
);
create index if not exists login_attempt_email_at on login_attempt (email, at desc);
create index if not exists login_attempt_ip_at on login_attempt (ip, at desc) where ip is not null;
create index if not exists login_attempt_at on login_attempt (at);

grant select, insert, delete on login_attempt to bpi_app;
grant usage, select on sequence login_attempt_id_seq to bpi_app;

-- ---------------------------------------------------------------------------
-- Workspaces em que o usuário tem vínculo ativo (página inicial após o login).
-- SECURITY DEFINER: a aplicação não lê app_user nem membership fora da RLS.
-- ---------------------------------------------------------------------------
create or replace function user_workspaces(p_email text)
returns table (workspace_id uuid, name text, role text)
language sql stable security definer set search_path = public, pg_temp as $$
  select w.id, w.name, m.role
    from membership m
    join app_user u on u.id = m.user_id
    join workspace w on w.id = m.workspace_id
   where lower(u.email) = lower(trim(p_email))
     and m.status = 'ativo'
   order by w.name
$$;

revoke all on function user_workspaces(text) from public;
grant execute on function user_workspaces(text) to bpi_app;
