-- 007_outbox_attachment.sql — Anexo HTML no outbox (book enviado a quem não tem conta).
alter table outbox_message
  add column if not exists attachment_name text check (length(attachment_name) <= 200),
  add column if not exists attachment_html text check (length(attachment_html) <= 2000000),
  add constraint outbox_attachment_pair check ((attachment_name is null) = (attachment_html is null));
