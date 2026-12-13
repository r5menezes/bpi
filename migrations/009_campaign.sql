-- 009_campaign.sql — Blueprint 3.5: campanha.
alter table artifact drop constraint if exists artifact_kind_check;
alter table artifact add constraint artifact_kind_check
  check (kind in ('team_report', 'executive_report', 'receivables_book', 'campaign_book', 'csv', 'pdf', 'draft_email'));

create table campaign_ingest (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references workspace(id) on delete cascade,
  channel text not null check (length(channel) between 1 and 80),
  filename text not null check (length(filename) between 1 and 200),
  sha256 char(64) not null,
  byte_size int not null check (byte_size between 1 and 2097152),
  content text not null,
  rows_read int not null default 0,
  rows_imported int not null default 0,
  rows_rejected int not null default 0,
  rejected jsonb not null default '[]',
  imported_by text not null,
  imported_at timestamptz not null default now(),
  unique (workspace_id, sha256)
);

create table campaign_metric (
  id uuid primary key default gen_random_uuid(),
  workspace_id uuid not null references workspace(id) on delete cascade,
  ingest_id uuid not null references campaign_ingest(id) on delete cascade,
  channel text not null,
  post_date date not null,
  post_id text not null,
  post_title text not null default '',
  impressions bigint not null check (impressions >= 0),
  clicks bigint not null check (clicks >= 0),
  engagements bigint not null check (engagements >= 0),
  followers bigint check (followers is null or followers >= 0),
  source_line int not null check (source_line > 0),
  raw text not null default '',
  unique (workspace_id, channel, post_date, post_id)
);

do $$
declare t text;
begin
  foreach t in array array['campaign_ingest', 'campaign_metric'] loop
    execute format('alter table %I enable row level security', t);
    execute format('alter table %I force row level security', t);
    execute format(
      'create policy ws_isolation on %I using (workspace_id = nullif(current_setting(''app.workspace_id'', true), '''')::uuid) with check (workspace_id = nullif(current_setting(''app.workspace_id'', true), '''')::uuid)', t);
  end loop;
end $$;

grant select, insert, update, delete on campaign_ingest, campaign_metric to bpi_app;
