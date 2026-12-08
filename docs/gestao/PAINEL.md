# Painel do projeto BPI

Mantido pela skill `gestor-projetos`. Fatos vêm do git e dos testes; se divergir, o git vence.

## Status (07/12/2026)

🟡 **Amarelo.** O blueprint 3.1 (relatório semanal) está completo e testado, mas a sprint S2 ainda
não foi enviada ao GitHub nem revisada em PR.

| Sprint | Branch | Situação |
|---|---|---|
| S1 Núcleo + relatório semanal + autenticação | `s1-*` | ✅ concluída (PR #1, 03/12/2026) |
| S2 Carência, revisão e canais | `s2-carencia-revisao-canais` | 🟡 3 commits locais, falta push + PR |

**Saúde do código:** 91 testes (90 passam; a integração com Mailpit precisa do Mailpit no ar).

## Próximos passos

| # | Passo | Esforço | Valor | Depende de |
|---|---|---|---|---|
| 1 | Enviar S2 ao GitHub e abrir PR para a `main` | P | alto (fecha a sprint) | ok do dono |
| 2 | Escolher o próximo blueprint do roadmap | P | alto (define S3) | decisão D3 |
| 3 | Regravar vídeo e screenshots da demo com o elenco novo | M | médio (vendas) | decisão D2 |
| 4 | Alerta de job que falhou de vez (rodada parada sem aviso) | P | médio | — |

## Roadmap (do README)

3.5 Campanha · 3.3 Contratos e pagamentos · 3.4 Coleções · 3.2 Book da diretoria · Grant Radar ·
conectores de chat (WhatsApp, Slack, Teams). Ordem ainda **não decidida** (D3).

## Decisões pendentes

| ID | Pergunta | Opções | Recomendação |
|---|---|---|---|
| D1 | O seed da demo pode criar semanas passadas para o painel ter histórico? | (a) sim, exceção na regra de datas; (b) não, histórico só com uso real | (a): demo sem histórico vende menos; registrar a exceção no `AGENTS.md` |
| D2 | Regravar a demo agora ou depois da S3? | agora / depois | agora, se houver reunião com cliente em vista; senão depois |
| D3 | Qual o próximo blueprint? | ver roadmap | 3.3 Contratos e pagamentos: mais próximo de finanças, onde você valida o problema sozinho |

## Riscos

| Risco | Prob. | Impacto | Mitigação | Dono |
|---|---|---|---|---|
| Trabalho só local (S2 sem push): perda se o disco falhar | média | alto | push da branch | dono |
| Job que falha de vez deixa a rodada parada sem ninguém saber | baixa | alto | passo 4 | dev |
| Agente rodando como root cria arquivos com dono errado | média | baixo | abrir o Claude Code como o usuário normal | dono |
| Demo mostra nomes e fluxo antigos | alta | médio | D2 | dono |

## Dívidas técnicas (pequenas, sem urgência)

- Erro 400 ao devolver sem escolher ninguém aparece como JSON cru, não como página.
- `_latest_config` e `tick_schedules` escolhem a versão de configuração de formas diferentes.
- Sem pool de conexões (cada requisição abre uma); suficiente para o piloto.
- Aviso de depreciação do `TestClient` nos testes.
