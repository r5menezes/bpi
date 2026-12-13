-- 008_contracts_and_payments.sql — Blueprint 3.3: Contratos e pagamentos.
--
-- Entrada fase 1: arquivo CSV (recebíveis e contratos) enviado pelo gestor.
-- O original fica guardado com hash; cada número do book aponta para a linha.
-- Nada é enviado ao sacado sem aprovação (approval_request + outbox).

-- O book do 3.3 é um artefato próprio (não é o relatório da equipe).
alter table artifact drop constraint if exists artifact_kind_check;
alter table artifact add constraint artifact_kind_check
  check (kind in ('team_report', 'executive_report', 'receivables_book', 'csv', 'pdf', 'draft_email'));

create table ingest_file (
  id             uuid primary key default gen_random_uuid(),
  workspace_id   uuid not null references workspace(id) on delete cascade,
  kind           text not null check (kind in ('receivables', 'contracts')),
  filename       text not null check (length(filename) between 1 and 200),
  sha256         char(64) not null,
  byte_size      int  not null check (byte_size between 1 and 2097152),
  content        text not null,
  rows_read      int  not null default 0 check (rows_read >= 0),
  rows_imported  int  not null default 0 check (rows_imported >= 0),
  rows_rejected  int  not null default 0 check (rows_rejected >= 0),
  rejected       jsonb not null default '[]',
  imported_by    text not null,
  imported_at    timestamptz not null default now(),
  unique (workspace_id, sha256)
);

create table receivable (
  id              uuid primary key default gen_random_uuid(),
  workspace_id    uuid not null references workspace(id) on delete cascade,
  external_id     text not null check (length(external_id) between 1 and 80),
  debtor_name     text not null check (length(debtor_name) between 1 and 200),
  debtor_doc      text check (debtor_doc is null or length(debtor_doc) <= 32),
  due_date        date not null,
  amount_cents    bigint not null check (amount_cents > 0),
  paid_cents      bigint not null default 0 check (paid_cents >= 0),
  paid_at         date,
  source_file_id  uuid references ingest_file(id) on delete set null,
  source_line     int check (source_line is null or source_line > 0),
  raw             text,
  last_dunned_at  date,
  created_at      timestamptz not null default now(),
  updated_at      timestamptz not null default now(),
  unique (workspace_id, external_id),
  check (paid_cents <= amount_cents)
);

create table contract (
  id                uuid primary key default gen_random_uuid(),
  workspace_id      uuid not null references workspace(id) on delete cascade,
  supplier_name     text not null check (length(supplier_name) between 1 and 200),
  description       text not null default '' check (length(description) <= 200),
  ends_on           date,
  notice_days       int not null default 0 check (notice_days between 0 and 730),
  amount_cents      bigint check (amount_cents is null or amount_cents > 0),
  index_name        text check (index_name is null or length(index_name) <= 40),
  index_percent     numeric(7, 4) check (index_percent is null or index_percent between -50 and 100),
  readjustment_on   date,
  source_file_id    uuid references ingest_file(id) on delete set null,
  source_line       int check (source_line is null or source_line > 0),
  raw               text,
  created_at        timestamptz not null default now(),
  updated_at        timestamptz not null default now(),
  unique (workspace_id, supplier_name, description)
);

create index receivable_open on receivable (workspace_id, due_date)
  where paid_cents < amount_cents;

do $$
declare t text;
begin
  foreach t in array array['ingest_file', 'receivable', 'contract'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format(
      'create policy ws_isolation on %I
         using (workspace_id = nullif(current_setting(''app.workspace_id'', true), '''')::uuid)
         with check (workspace_id = nullif(current_setting(''app.workspace_id'', true), '''')::uuid)', t);
  end loop;
end
$$;

grant select, insert, update, delete on ingest_file, receivable, contract to bpi_app;
