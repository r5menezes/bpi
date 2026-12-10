---
name: novo-blueprint
description: Roteiro para implementar um blueprint novo do BPI (3.2 Book da diretoria, 3.3 Contratos e pagamentos, 3.4 Coleções, 3.5 Campanha, Grant Radar) seguindo o padrão do relatório semanal. Use ao começar um blueprint, desenhar o fluxo de um agente novo ou estimar o trabalho de um item do roadmap.
---

# Novo blueprint

O modelo é `src/bpi/blueprints/weekly_report/` (3.1). Leia-o antes de começar.

## 1. Desenhe antes de codar (validar com o gestor de projetos/dono do produto)

Preencha em texto curto e confirme com o usuário:

| Pergunta | Exemplo no 3.1 |
|---|---|
| O que o gestor configura? | participantes, frentes, aprovadores, prazos |
| Qual o gatilho? (agenda, evento, manual) | toda sexta às 08:00 |
| O que o agente coleta e de quem? | atualização de cada participante, por link |
| O que é **calculado em código**? (números, prazos, status) | KPIs, atraso, ordem das frentes |
| O que o LLM pode redigir? (só texto, nunca número/nome/decisão) | resumo executivo |
| Onde entra a aprovação humana? | antes de publicar; devolver para correção |
| O que sai, por qual canal, para quem? | painel + e-mail para `diretoria@` |
| Qual evidência fica guardada? | resposta original com hash |

## 2. Estrutura

```
src/bpi/blueprints/<id>/
  __init__.py
  logic.py     # regras puras: params (pydantic), prazos, cálculos, render. Sem SQL, sem rede.
  service.py   # orquestração + SQL em workspace_tx; JOB_HANDLERS = {"<id>.passo": handler}
```

- `BLUEPRINT_ID` em `logic.py`; parâmetros validados por um `BaseModel` (como `WeeklyParams`).
- Registre os handlers em `src/bpi/worker.py` (`HANDLERS = {**weekly.JOB_HANDLERS, **novo.JOB_HANDLERS}`).
- Agendamento: siga `tick_schedules` (idempotente; config inválida de um workspace não derruba os outros).
- Saídas: sempre `approval_request` → `outbox_message` (`bpi.core.outbox.queue_message`). Nunca
  chame conector direto.
- Auditoria: `bpi.core.audit.log` em cada decisão e envio.
- LLM: fora de transação, com fallback por regras e validação (veja `_executive_draft`).
- Tabelas: skill `nova-migracao`. Telas: templates em `src/bpi/web/templates/`, PT-BR.

A entrega final é um book: monte o dicionário em `logic.py` (modelo: `build_book`) e renderize
com `bpi.core.book.render`. Não crie outro formato de relatório.

## 3. Testes (mínimo)

- `tests/test_<id>_logic.py`: regras puras, sem banco (rápidos).
- `tests/test_<id>_flow.py`: fluxo ponta a ponta com o relógio fixo, incluindo: aprovação,
  recusa, prazo vencido, isolamento entre workspaces, job repetido sem duplicar efeito.
- Exemplos com o elenco e as datas do `AGENTS.md`.

## 4. Fechamento

- Atualize a tabela de status do `README.md` e o `docs/gestao/PAINEL.md`.
- Skill `testar` com integrações. Branch `sN-<slug>`, PR para a `main`.
