# Fichas de blueprint

Desenho de cada blueprint do BPI. Cada blueprint é um **modelo de domínio próprio**, ligado a
uma área da mesma empresa (gestão, finanças, marketing, operações, diretoria). Eles **não são
variações do 3.1**: muda o gatilho, a origem do dado, a regra e o book.

O que todos compartilham é o **contrato da plataforma** — não a rotina:

- a entrega é um **book** (`bpi.core.book`);
- toda ação externa passa por **aprovação** e **outbox**;
- cada número tem **origem e evidência** (linha, página, URL ou resposta, com hash);
- número, prazo e data em **código**; a IA só extrai e redige;
- PT-BR e horário de Brasília; dados isolados por workspace.

A ficha fixa o desenho antes de codar (skill `novo-blueprint`). Fonte dos originais:
`blueprints-consolidados.pt-BR.md`; o número citado é o do catálogo em português.

## Situação

A ordem abaixo é a do roadmap no `README.md` e no `PAINEL.md`; não é a ordem de execução. A
decisão D3 recomenda começar pelo **3.3 Contratos e pagamentos**.

| # | Blueprint | Área | Situação | Ficha |
|---|---|---|---|---|
| 3.1 | Relatório semanal | Gestão | ✅ implementado | código em `src/bpi/blueprints/weekly_report/` |
| 3.5 | Campanha | Marketing | ✅ implementado | [3.5-campanha.md](3.5-campanha.md) · [walkthrough](3.5-walkthrough.md) |
| 3.3 | Contratos e pagamentos | Finanças | ✅ implementado | [3.3-contratos-e-pagamentos.md](3.3-contratos-e-pagamentos.md) · [walkthrough](3.3-walkthrough.md) |
| 3.4 | Coleções | Operações | 📝 desenho | [3.4-colecoes.md](3.4-colecoes.md) |
| 3.2 | Visão consolidada dos books | Diretoria | 📝 desenho | [3.2-visao-consolidada.md](3.2-visao-consolidada.md) |
| — | Radar (exemplo, fora do MVP) | Estratégia / Inovação | 📝 desenho | [exemplo-radar.md](exemplo-radar.md) |

## As perguntas de desenho

Todo blueprint responde às mesmas perguntas; **as respostas é que mudam**:

| Pergunta | 3.1 (gestão) | Radar (estratégia) |
|---|---|---|
| O que o gestor configura? | participantes, frentes, aprovadores, prazos | fontes autorizadas, perfil, filtro |
| Qual o gatilho? | toda sexta às 08:00 | dias úteis às 07:30 |
| O que coleta e de onde? | atualização de cada pessoa, por link | feed/API de fora, por allowlist |
| O que é calculado em código? | KPIs, atraso, ordem das frentes | dedupe, cobertura, prazos, ordenação |
| O que a IA pode redigir? | resumo executivo | relevância e parágrafo com citação |
| Onde entra a aprovação? | antes de publicar | nada é publicado |
| O que sai e por qual canal? | painel + e-mail | book + chat |
| Qual evidência fica? | resposta original com hash | URL, data, trecho e hash |

## Como os modelos se relacionam

| Modelo | Relação |
|---|---|
| 3.1 Relatório semanal | independente |
| 3.5 Campanha | independente |
| 3.3 Contratos e pagamentos | independente |
| 3.4 Coleções | independente; pode guardar a saída dos outros |
| 3.2 Visão consolidada | **complementar**: lê os books aprovados de 3.1, 3.3 e 3.5 |
| Radar | independente; **não** complementa o 3.1 |

Complementar não é acoplamento: o 3.2 depende de books aprovados, mas cada book continua valendo
sozinho. E o radar de notícias de IA não alimenta o relatório semanal — são perguntas diferentes,
de áreas diferentes.

## Fora do MVP

O radar (notícias de IA, catálogo nº 1; fomento, nº 11) é exemplo de modelo independente. A peça
nova — o **coletor externo** — está desenhada em [exemplo-radar.md](exemplo-radar.md). Depois do
MVP, os 23 do catálogo entram cada um no seu modelo, sobre o mesmo contrato de plataforma.
