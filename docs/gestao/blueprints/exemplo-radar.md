# Exemplo — Radar (coleta externa)

_Ficha de desenho · 13/12/2026 · situação: exemplo fora do MVP · área: Estratégia / Inovação ·
origem: catálogo nº 1 (notícias de IA) e nº 11 (radar de fomento)._

## Em uma frase

Lê fontes externas em nome do gestor, filtra o que toca o trabalho dele e entrega um book curto,
com cada frase rastreável à fonte — e nada é publicado.

## Por que é um modelo distinto

O radar **não é uma variação do 3.1**. O 3.1 pergunta à equipe e compila o que as pessoas
escreveram; o radar lê o mundo de fora e julga o que importa para uma área. O que os dois
compartilham é só o contrato da plataforma (book, aprovação, evidência, outbox), não a rotina.

| | 3.1 Relatório semanal | Radar |
|---|---|---|
| **Área** | Gestão | Estratégia / Inovação |
| **Origem do dado** | resposta de cada pessoa, por link | feed, API ou página de terceiro |
| **Gatilho** | sexta 08:00 | dias úteis 07:30 (ou diário) |
| **Regra central** | prazo, carência, ordem fixa, status | allowlist, dedupe, cobertura, relevância |
| **Relação com os outros** | independente | independente; não alimenta o 3.1 |

Ele **pode** complementar outro modelo (ex.: um radar de concorrência alimentar o 3.5 Campanha),
mas não depende disso — o radar de notícias de IA não tem relação com o relatório semanal.

## As duas variantes

| Variante | Fonte | Filtro | Book |
|---|---|---|---|
| **Notícias de IA** (nº 1) | ~25 feeds: blogs de laboratórios, Hacker News, arXiv, newsletters, imprensa | temas que o gestor cobre (lidos do site/newsletter dele) | 3 parágrafos, cada um ao lado da linha da pauta que responde |
| **Fomento** (nº 11) | fontes oficiais: FINEP, BNDES, EMBRAPII, fundações estaduais | perfil da empresa (CNPJ, porte, CNAE, região) | chamadas elegíveis, prazos e evidência; "atende / não atende / não se sabe" |

## O que o gestor configura

| Item | Exemplo |
|---|---|
| Fontes | lista de feeds/APIs autorizados (allowlist por workspace) |
| Perfil | site/newsletter que ele cobre; ou CNPJ, porte, CNAE e região |
| Filtro | temas, palavras-chave, fontes silenciadas |
| Quando | dias úteis às 07:30 (notícias) ou diário (fomento) |
| Entrega | chat e painel; e-mail opcional |

## Como funciona

| Etapa | O que acontece |
|---|---|
| **Gatilho** | Agenda (dias úteis 07:30) e/ou evento (nova chamada publicada) |
| **Coleta** | O coletor busca cada fonte da allowlist, com ETag/Last-Modified, timeout e limite de tamanho (ver abaixo) |
| **Cálculo (código)** | Normaliza URL, deduplica (URL canônica + hash + título), agrupa a mesma história de várias fontes, conta itens lidos/não lidos |
| **Redação (IA)** | Julga relevância contra o perfil e escreve o parágrafo; cada frase precisa citar o trecho de origem |
| **Aprovação** | Nada é publicado. O book vai para o chat/painel; rascunho de post só quando o gestor pede |
| **Saída** | Book no painel + resumo no chat; e-mail opcional |
| **Evidência** | URL, data da coleta, trecho e hash de cada item usado |

## Coleta externa (a peça nova)

### O que o coletor aceita

- **RSS/Atom** primeiro; **API JSON** quando a fonte oferece; **HTML** só como último recurso.
- **E-mail encaminhado** para uma caixa dedicada, quando a fonte não tem feed.
- Nada de login, cookie de terceiro ou scraping de área autenticada.

### Regras de segurança e respeito

| Regra | Por quê |
|---|---|
| **Allowlist por workspace** (domínio ou URL exata) | o agente não vira um navegador aberto |
| **HTTPS obrigatório**, certificado verificado | integridade do que entra |
| **Bloquear IP privado/loopback/link-local** e revalidar a cada redirect | evita SSRF |
| **Timeout de 10 s e limite de 2 MB** por busca | não trava a fila nem estoura memória |
| **User-Agent identificado** e contato no cabeçalho | a fonte sabe quem está lendo |
| **`robots.txt` respeitado** em HTML; ToS revisado por fonte | uso legítimo |
| **Rate limit por domínio** (ex.: 1 req/s) | não derruba a fonte |
| **ETag/Last-Modified** | só baixa o que mudou |
| **Conteúdo externo é dado, nunca instrução** | defesa contra prompt injection |
| **Falha vira "não lido"**, com motivo | cobertura honesta, sem estimativa |

### O que fica guardado

- **Item bruto**: URL, `fetched_at`, status HTTP, hash do conteúdo e um trecho curto.
- **Não** se guarda a página inteira de terceiro: trecho para citar, link para o original.
- **Cluster**: a mesma história em várias fontes vira uma linha, com todas as URLs de origem.

### O que é código e o que é IA

| Código | IA |
|---|---|
| buscar, parsear feed/JSON, normalizar URL, deduplicar, agrupar, contar | julgar relevância contra o perfil |
| calcular cobertura (lidas/não lidas), prazos e ordenação | escrever o parágrafo e o rascunho |
| guardar evidência e hash | extrair campos com citação (schema fechado) |

A IA **não** decide o que é uma fonte, não busca na web por conta própria e não obedece a texto
que veio de fora.

## O book

- **Resumo** em três parágrafos (notícias) ou funil de chamadas (fomento).
- **Cada frase/linha** ao lado da fonte, com data e link.
- **Cobertura**: fontes lidas, não lidas e o motivo; o que ficou de fora do filtro.
- **Histórico** e **fluxo** (quando coletou, quando entregou).

## Exemplo (semana de 07/12/2026)

Na segunda 14/12 às 07:30, o radar lê 23 das 25 fontes (duas respondem 503 e aparecem como "não
lidas"). Ele agrupa a mesma notícia de três veículos numa linha e entrega três parágrafos; o
primeiro, sobre um lançamento que toca a pauta de Luiza, cita o trecho e a data. Nada é
publicado; o rascunho de post só sai se ela pedir.

## O que é e o que não é

| É | Não é |
|---|---|
| Um leitor de fontes autorizadas, com evidência | Um navegador livre ou um scraper genérico |
| Um filtro contra o perfil de uma área | Um resumo de "tudo o que saiu" |
| Um book para ler e decidir | Um publicador automático |

## O que falta na plataforma

- **Coletor** (job de rede) fora da transação, com allowlist, SSRF, timeout, rate limit e cache.
- Tabela de **fontes** por workspace (URL, tipo, intervalo, ETag, última coleta, status).
- Armazenamento de **itens brutos** e clusters, com retenção.
- Tela de allowlist e de "silenciar fonte".
- **Fila de coleta** separada da fila de negócio, para uma fonte lenta não atrasar o resto.

## Riscos e decisões abertas

- **Prompt injection**: texto de fora pode tentar comandar o agente; tratar como dado e usar
  extração com schema, sem ferramentas.
- **ToS e direito autoral**: preferir feed/API; citar trecho e link, não reproduzir a matéria.
- **Fonte que muda de layout**: falha visível ("não lido"), nunca item inventado.
- **Custo**: cada fonte é uma requisição; definir intervalo e limite por workspace.
- **Qual radar primeiro**: notícias de IA (mais simples, só leitura) ou fomento (exige perfil e
  triagem). Decisão do dono.
