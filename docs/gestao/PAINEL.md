# Painel do projeto BPI

Mantido pela skill `gestor-projetos`. Fatos vêm do git e dos testes; se divergir, o git vence.

## Status (10/12/2026)

🟢 **Verde.** O primeiro modelo (relatório semanal) está fechado e testado; falta revisar o PR da S2.

| Sprint | Branch | Situação |
|---|---|---|
| S1 Núcleo + relatório semanal + autenticação | `s1-*` | ✅ concluída (PR #1, 03/12/2026) |
| S2 Carência, revisão, canais e book | `s2-carencia-revisao-canais` | 🟡 no GitHub; falta abrir e revisar o PR |
| S3 Bases de exemplo e Contas a receber | a criar | ⏳ |

**Saúde do código:** 97 testes: 95 passam, 2 pulados (integrações Ollama e Mailpit). Rodado em 10/12/2026.

## Próximos passos

| # | Passo | Esforço | Valor | Depende de |
|---|---|---|---|---|
| 1 | Abrir e revisar o PR da S2 | P | alto (fecha a sprint) | dono |
| 2 | Desenhar contas a receber e criar as planilhas de exemplo | M | alto | dono (regras de negócio) |
| 3 | Tela de configuração do relatório (hoje só um desenvolvedor configura) | M | alto para o piloto | — |
| 4 | Alerta de job que falhou de vez | P | médio | — |
| 5 | Pôr `demo/` sob backup e regravar com o book | M | médio | D2 |

## Roadmap (do README)

3.5 Campanha · 3.3 Contratos e pagamentos · 3.4 Coleções · 3.2 Visão consolidada dos books · Grant Radar ·
conectores de chat (WhatsApp, Slack, Teams). Ordem ainda **não decidida** (D3).

## Decisões pendentes

| ID | Pergunta | Opções | Recomendação |
|---|---|---|---|
| D2 | Regravar a demo agora ou depois da S3? | agora / depois | agora, se houver reunião com cliente em vista; senão depois |
| D3 | Qual o próximo blueprint? | ver roadmap | 3.3 Contratos e pagamentos: mais próximo de finanças, onde você valida o problema sozinho |

## Riscos

| Risco | Prob. | Impacto | Mitigação | Dono |
|---|---|---|---|---|
| Pasta `demo/` sem backup (fora do git): perda se o disco falhar | média | médio | passo 5 | dono |
| PR único da S2 + 4 blueprints fica grande demais para revisar | média | médio | um PR por blueprint, cada um em branch própria | dono |
| Job que falha de vez deixa a rodada parada sem ninguém saber | baixa | alto | passo 4 | dev |
| Demo mostra nomes e fluxo antigos | alta | médio | D2 | dono |

## Dívidas técnicas (pequenas, sem urgência)

- Erro 400 ao devolver sem escolher ninguém aparece como JSON cru, não como página.
- `_latest_config` e `tick_schedules` escolhem a versão de configuração de formas diferentes.
- Sem pool de conexões (cada requisição abre uma); suficiente para o piloto.
- Aviso de depreciação do `TestClient` nos testes.
