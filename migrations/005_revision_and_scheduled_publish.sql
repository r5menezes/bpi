-- 005_revision_and_scheduled_publish.sql — Devolver para correção e publicação agendada.
--
-- Devolver: a rodada volta a 'collecting' com uma janela de revisão; quem foi
-- escolhido recebe o comentário do gestor e corrige pelo mesmo link. Depois a
-- compilação roda de novo e abre uma nova aprovação (nova versão do artefato).
--
-- Publicação: aprovar antes de deliver_at deixa a execução em 'approved' e agenda
-- a publicação para deliver_at; aprovar depois publica na hora.

alter table checkin_cycle
  add column if not exists revision_round int not null default 0 check (revision_round >= 0),
  add column if not exists revision_deadline_at timestamptz,
  add column if not exists revision_comment text
    check (revision_comment is null or length(revision_comment) between 1 and 500);

alter table checkin_request
  add column if not exists revision_requested_at timestamptz;
