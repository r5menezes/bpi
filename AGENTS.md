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

Use a semana corrente ou a próxima em relação à data de criação do exemplo, nunca semanas
passadas. Os testes usam a semana de **07/12/2026** (segunda): prazo sexta 11/12 às 18:00,
carência até domingo 13/12 às 23:59, entrega segunda 14/12 às 08:00 (`tests/conftest.py`, `sp()`).
Teste que dependa do relógio real deve fixá-lo (ex.: `monkeypatch.setattr(web, "now_utc", ...)`).
