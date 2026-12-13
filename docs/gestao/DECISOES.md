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
| 10/12/2026 | A entrega final de cada blueprint é um book no mesmo formato (indicadores, achados com fonte, histórico, fluxo); o "3.2 Book da diretoria" passa a ser uma visão consolidada, depois | book como agente separado | é o resultado de cada agente, não um produto à parte | dono |
| 10/12/2026 | Diretoria recebe o book anexo ao e-mail, sem login | conta de leitura; link secreto | quem recebe não precisa de conta e não há link aberto | dono |
| 10/12/2026 | Horários exibidos em Brasília (fuso do workspace); fuso por usuário fica para depois | UTC | leitura direta por quem recebe | dono |
| 10/12/2026 | Semanas anteriores são permitidas como histórico em demo e seed, com dados fictícios (resolve D1) | nunca criar semanas passadas | demo sem histórico não mostra o valor | dono |
| 11/12/2026 | Frase do conceito aprovada: o BPI é a equipe de agentes do gestor que faz de tudo numa pequena empresa brasileira, com book em PT-BR e aprovação antes de qualquer envio (`docs/gestao/CONCEITO.md`) | conceito de ERP; chat de atendimento ao cliente | mercado de ERP e atendimento já está saturado; a tese é rotina de back-office com aprovação | dono |
| 13/12/2026 | A próxima entrada será um chat interno em app web responsivo/PWA; o e-mail permanece como saída e WhatsApp, Slack e Teams ficam depois | app nativo primeiro; chat externo primeiro; formulários como entrada | menor esforço para validar conversa, reaproveita login e serviços existentes, e mantém aprovação, auditoria e outbox | dono |
