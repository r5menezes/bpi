# Painel do projeto BPI

Mantido pela skill `gestor-projetos`. Fatos vêm do git e dos testes; se divergir, o git vence.

## Status (13/12/2026)

🟢 **Verde.** A sprint atual fechou os blueprints 3.3 e 3.5 com entrada por arquivo, books, aprovação, auditoria e envio por e-mail. O próximo gargalo é transformar o app na porta de entrada conversacional.

| Sprint | Branch | Situação |
|---|---|---|
| S1 Núcleo + relatório semanal + autenticação | `s1-*` | ✅ concluída (PR #1, 03/12/2026) |
| S2 Carência, revisão, canais e book | `s2-carencia-revisao-canais` | ✅ concluída; PR desta entrega |
| S3 Blueprints financeiros e marketing | `s2-carencia-revisao-canais` | ✅ 3.3 e 3.5 implementados |
| S4 Chat interno como porta de entrada | a criar | ⏭ próxima sprint |

**Saúde do código:** 131 testes passam, 2 pulados (integrações Ollama e Mailpit). Os blueprints 3.3 e 3.5 estão implementados e validados por fluxo ponta a ponta.

## Próximos passos

| # | Passo | Esforço | Valor | Depende de |
|---|---|---|---|---|
| 1 | Implementar chat interno e cartão de confirmação para contratos | G | alto | decisão do dono registrada |
| 2 | Extrair o motor conversacional comum aos blueprints | M | alto | passo 1 |
| 3 | Testar confirmação, correção, RLS e idempotência | M | alto | passo 1 |
| 4 | PWA instalável e revisão da experiência no celular | M | médio | passo 1 |
| 5 | Abrir e revisar o PR desta sprint | P | alto | dono |

## Roadmap (do README)

Chat interno → 3.4 Coleções → 3.2 Visão consolidada dos books → Grant Radar →
conectores externos (WhatsApp, Slack, Teams).

## Decisões pendentes

| ID | Pergunta | Opções | Recomendação |
|---|---|---|---|
| D2 | Regravar a demo agora ou depois da S3? | agora / depois | agora, se houver reunião com cliente em vista; senão depois |
| D3 | Qual o próximo blueprint? | ver roadmap | 3.5 Campanha: independente, reutiliza o fluxo de importação, cálculo, aprovação e book |
| D4 | Qual a porta de entrada do produto? | app nativo; chat externo; app web/PWA | app web/PWA com chat interno: valida mais rápido e preserva o e-mail como saída |

## Riscos

| Risco | Prob. | Impacto | Mitigação | Dono |
|---|---|---|---|---|
| Pasta `demo/` sem backup (fora do git): perda se o disco falhar | média | médio | passo 5 | dono |
| A IA pode extrair campo errado no chat | média | alto | cartão de confirmação, validação estruturada e auditoria | dev |
| Job que falha de vez deixa a rodada parada sem ninguém saber | baixa | alto | passo 4 | dev |
| Demo mostra nomes e fluxo antigos | alta | médio | D2 | dono |

## Dívidas técnicas (pequenas, sem urgência)

- Erro 400 ao devolver sem escolher ninguém aparece como JSON cru, não como página.
- `_latest_config` e `tick_schedules` escolhem a versão de configuração de formas diferentes.
- Sem pool de conexões (cada requisição abre uma); suficiente para o piloto.
- Aviso de depreciação do `TestClient` nos testes.
