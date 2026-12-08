# Registro de decisões

Append-only: decisão nova que muda uma antiga entra como nova linha citando a anterior.

| Data | Decisão | Alternativas | Motivo | Quem |
|---|---|---|---|---|
| 03/12/2026 | Exemplos usam só os 10 nomes e sobrenomes mais frequentes do Censo 2022 (IBGE) | nomes livres | consistência entre testes, demo e mockups; evita nomes estrangeiros ou inventados | dono |
| 04/12/2026 | `AGENTS.md` é a fonte única de convenções para qualquer agente; `CLAUDE.md` só o importa; teste automático verifica nomes e e-mails | regras só no `CLAUDE.md` | funciona com Claude, Codex, Cursor etc.; o teste impede desvio | dono |
| 04/12/2026 | `diretoria@` e `nao-responda@` são as únicas caixas funcionais; e-mail de pessoa leva o nome dela | e-mails por cargo (`gestor@`) | separar pessoa de função | dono |
| 04/12/2026 | Na devolução, só quem o gestor marcou pode reenviar; devolver exige marcar alguém; o formulário vem com a resposta anterior | reabrir para todos | quem não foi chamado não altera o que o gestor já leu | dono |
| 04/12/2026 | Resposta depois do prazo é recusada pelo horário, mesmo antes de o worker compilar | depender do worker | regra previsível, sem janela | dono |
| 04/12/2026 | Erro de autenticação do SMTP conta como temporário | tratar como definitivo | uma senha errada não pode descartar a fila inteira | dono |
| 07/12/2026 | Receitas de trabalho viram skills em `.claude/skills/`, listadas no `AGENTS.md`; gestão do projeto em `docs/gestao/` | só conversa | o que se aprende em uma sessão vale para as próximas e para outros agentes | dono |
