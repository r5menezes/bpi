-- 006_grace_and_channels.sql — Carência de respostas e outbox aberto a vários canais.

-- ---------------------------------------------------------------------------
-- Carência: o prazo (deadline_at) continua o mesmo; respostas até close_at entram
-- como "com atraso" e a compilação roda em close_at.
-- ---------------------------------------------------------------------------
alter table checkin_cycle add column if not exists close_at timestamptz;
update checkin_cycle set close_at = deadline_at where close_at is null;
alter table checkin_cycle alter column close_at set not null;
alter table checkin_cycle add constraint checkin_cycle_close_window
  check (deadline_at <= close_at and close_at < deliver_at);

-- ---------------------------------------------------------------------------
-- Outbox: qualquer canal (email, whatsapp, slack, teams, telegram...). O despachante
-- só envia canais com conector configurado; o resto espera na fila.
-- ---------------------------------------------------------------------------
alter table outbox_message drop constraint if exists outbox_message_channel_check;
alter table outbox_message add constraint outbox_message_channel_check
  check (channel ~ '^[a-z][a-z0-9_]{1,31}$');

alter table outbox_message drop constraint if exists outbox_message_status_check;
alter table outbox_message add constraint outbox_message_status_check
  check (status in ('queued', 'sending', 'sent', 'failed'));

alter table outbox_message
  add column if not exists attempts        int not null default 0,
  add column if not exists next_attempt_at timestamptz not null default now(),
  add column if not exists locked_at       timestamptz,
  add column if not exists last_error      text,
  add column if not exists provider_ref    text;   -- id devolvido pelo provedor/conector

drop index if exists outbox_queued;
create index if not exists outbox_ready on outbox_message (next_attempt_at, created_at)
  where status = 'queued';

-- O despachante roda no worker (BYPASSRLS): lê e atualiza mensagens de todos os workspaces.
grant select, update on outbox_message to bpi_worker;
