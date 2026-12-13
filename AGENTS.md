# Convenções do projeto BPI

Fonte única das convenções para pessoas e para qualquer agente de código (Claude Code, Codex,
Cursor, Gemini, Copilot...). O `CLAUDE.md` só importa este arquivo; edite aqui.

As regras de exemplos são **verificadas por teste**: `pytest tests/test_conventions.py`.
Mudou a convenção? Atualize este arquivo **e** as listas em `tests/test_conventions.py` no mesmo commit.

## Pessoas nos exemplos

Em **todo exemplo** (testes, seeds, demos, vídeos, mockups, documentação, prompts de exemplo),
nomes de pessoas vêm só dos 10 nomes e 10 sobrenomes mais frequentes do Censo 2022 do IBGE
(fonte: https://censo2022.ibge.gov.br/nomes · API `servicodados.ibge.gov.br/api/v3/nomes/2022/localidade/0/ranking/{nome|sobrenome}`).

| | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 |
|---|---|---|---|---|---|---|---|---|---|---|
| **Nomes** | Maria | José | Ana | João | Antônio | Francisco | Pedro | Carlos | Lucas | Luiz |
| **Sobrenomes** | Silva | Santos | Oliveira | Souza | Pereira | Ferreira | Lima | Alves | Rodrigues | Costa |

Variações permitidas:
- **Feminino/masculino** dos 10 nomes: Antônia, Francisca, Joana, Carla, Luiza.
- **Compostos** só com nomes da lista: Ana Maria, Maria José, João Pedro, José Carlos, Luiz Carlos,
  Antônio Carlos, Ana Luiza, João Lucas, Pedro Lucas, Maria Antônia.
- **Sobrenome** só quando precisar distinguir pessoas ou o contexto pedir nome completo
  (ex.: Maria Silva e Maria Santos).
- **E-mail**: minúsculas, sem acento, ponto entre as partes, domínio `exemplo.com.br` (testes e
  documentação) ou `demo.com.br` (demo): `joao.pedro@exemplo.com.br`.
- **E-mail de pessoa leva o nome da pessoa**, nunca o cargo: `luiza@exemplo.com.br`, não
  `gestor@exemplo.com.br`.
- **Caixas funcionais** (não são pessoas) são as únicas exceções: `diretoria@` (destinatários do
  relatório) e `nao-responda@` (remetente).

Nada de nomes de outras fontes (referências estrangeiras, nomes inventados, "Fulano", "Gestor
Demo"). Elenco padrão do blueprint 3.1, mantenha-o estável entre testes, demo e mockups:

| Pessoa | E-mail | Frente | Papel no exemplo |
|---|---|---|---|
| Maria | `maria@` | Comercial | levanta o item de atenção |
| José | `jose@` | Financeiro | responde perto do prazo |
| João Pedro | `joao.pedro@` | Operações | não responde / responde com atraso |
| Ana | `ana@` | Marketing | responde no prazo |
| Luiza | `luiza@` | — | gestora (aprova) |
| Carlos | `carlos@` | — | operador (não pode aprovar) |
| Francisca | `francisca@` | — | usuária de outro workspace |
| Antônio | `antonio@` | — | segundo gestor (fora da lista de aprovadores) |
| Pedro | `pedro@` | — | quem não está na rodada / conta inexistente |

## Datas nos exemplos

Use a semana corrente ou a próxima em relação à data de criação do exemplo. Semanas anteriores
são permitidas **só como histórico** (seed, demo, gráficos), sempre com dados fictícios. Os testes usam a semana de **07/12/2026** (segunda): prazo sexta 11/12 às 18:00,
carência até domingo 13/12 às 23:59, entrega segunda 14/12 às 08:00 (`tests/conftest.py`, `sp()`).
Teste que dependa do relógio real deve fixá-lo (ex.: `monkeypatch.setattr(web, "now_utc", ...)`).

## Rodar e testar

- Python 3.12+; ambiente em `.venv` (`pip install -e ".[dev]"`).
- Testes de banco exigem `BPI_TEST_DATABASE_URL` e o banco **precisa terminar em `_test`**: o
  schema é derrubado e recriado a cada teste. Nunca aponte para o banco `bpi`.
- Suíte completa, com as integrações: `BPI_OLLAMA_TEST=1 BPI_MAILPIT_TEST=1 pytest -q`.
- Migrações: `python -m bpi.migrate`. Arquivo novo é `NNN_nome.sql`, em ordem; migração já
  aplicada é imutável (mudou? crie a próxima).

## Banco e isolamento

- Toda transação de negócio roda em `workspace_tx` (`SET LOCAL ROLE bpi_app` +
  `app.workspace_id`). Fora dele, só scripts administrativos e o worker (`bpi_worker`).
- Papéis: `bpi_app` (RLS) na web e dentro de cada job; `bpi_worker` (BYPASSRLS + fila) só no
  processo do worker. `BYPASSRLS` não é herdado por membership.
- Tabela nova nasce com RLS habilitada e policy por `app.workspace_id`.
- `audit_log` é append-only (privilégio + gatilho). Não altere nem apague eventos, nem "conserte"
  o histórico em migração ou script.
- Restauração de dump só com web e worker parados, e sempre para um backup com data no nome.

## Código

- `logic.py` = regras puras, números e prazos; `service.py` = orquestração e SQL. O LLM só
  reescreve o `summary` da versão executiva, nunca cria número, prazo, nome ou decisão.
- A entrega final de todo blueprint é um **book** (`bpi.core.book`): indicadores, achados com
  fonte e situação, histórico e fluxo. O mesmo arquivo vai ao painel e anexo, sem exigir login.
- Toda ação externa passa por `approval_request` e `outbox_message`. Conector novo implementa
  `send(OutboundMessage)` e usa `PermanentError` para falha definitiva.
- Chamada de LLM sempre **fora** de transação.
- Interface em PT-BR; timezone padrão do workspace `America/Sao_Paulo`; no banco, timestamps em
  UTC (`timestamptz`).
- Segredos só no `.env` (ignorado pelo git). Nunca em exemplo, documentação, teste, log ou commit.

## Git

- Branch de trabalho no padrão `sN-slug` (ex.: `s2-carencia-revisao-canais`); PR para a `main`.
- Mensagem de commit em português, no imperativo ("Adiciona...", "Endurece...", "Padroniza...").
- Não reescreva histórico já publicado. Mudou convenção? `AGENTS.md` e `tests/test_conventions.py`
  vão no mesmo commit.

## Skills (receitas de trabalho)

Procedimentos que se repetem ficam em `.claude/skills/<nome>/SKILL.md`. No Claude Code viram
comandos (`/testar`, `/gestor-projetos`...) e são acionados sozinhos pela descrição; **outros
agentes**: quando a tarefa bater com a coluna "Quando usar", leia o `SKILL.md` e siga-o.

| Skill | Quando usar |
|---|---|
| `testar` | rodar a suíte com segurança e interpretar falhas |
| `ambiente-local` | subir/derrubar serviços, diagnosticar, backup e restauração |
| `nova-migracao` | criar ou alterar tabela, coluna, função ou permissão |
| `novo-blueprint` | implementar um blueprint do roadmap |
| `novo-conector` | canal de saída novo (WhatsApp, Slack, Teams...) |
| `gestor-projetos` | status, planejamento de sprint, decisões, riscos, explicar termos |
| `criar-skill` | transformar um procedimento repetido em skill nova |

Skill nova entra nesta tabela no mesmo commit (o teste de convenções verifica). Gestão do
projeto (painel, decisões, glossário) fica em `docs/gestao/`.

## Contexto local (fora do repositório)

O estado desta máquina (portas, serviços, dumps, senhas de demo, histórico do que foi feito) fica
em `../AMBIENTE.md`, que não é versionado. Ele vale para este desktop, não para um clone novo.
