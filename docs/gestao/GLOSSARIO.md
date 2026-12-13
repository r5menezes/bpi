# Glossário: tecnologia explicada com finanças

| Termo | O que é no BPI | Analogia de finanças |
|---|---|---|
| **Repositório (git)** | O histórico completo do código | Livro diário: cada lançamento (commit) tem data, autor e descrição |
| **Commit** | Um conjunto de mudanças salvo com uma mensagem | Um lançamento contábil |
| **Branch** | Linha de trabalho separada (ex.: `s2-carencia-revisao-canais`) | Rascunho de fechamento antes de consolidar |
| **Pull request (PR)** | Pedido para juntar a branch na principal, com revisão | Aprovação do fechamento pelo controller |
| **Push** | Enviar os commits ao GitHub | Backup externo da contabilidade; antes disso só existe na sua máquina |
| **Teste automatizado** | Código que confere se outro código faz o certo | Conciliação automática: se não bate, acende o alerta |
| **Migração** | Script que altera a estrutura do banco | Lançamento de ajuste: não se apaga o antigo, faz-se um novo |
| **RLS (segurança por linha)** | O banco só mostra dados do workspace (cliente) atual | Segregação de funções e de clientes num mesmo sistema |
| **Workspace** | O espaço de um cliente (empresa) | Uma entidade dentro de um grupo: cada uma com seus livros |
| **Audit log** | Registro imutável de tudo que aconteceu | Trilha de auditoria; não se edita, só se acrescenta |
| **Outbox** | Fila do que vai ser enviado, gravada antes de enviar | Contas a pagar aprovadas aguardando a remessa ao banco |
| **Worker** | Processo que roda os trabalhos agendados | Tesouraria que executa a programação de pagamentos |
| **Fila de jobs / retry** | Tarefas pendentes; se falha, tenta de novo depois | Remessa rejeitada que volta para reprocessar |
| **Idempotência** | Repetir a ação não duplica o efeito | Não pagar a mesma nota duas vezes se a remessa for reenviada |
| **Conector** | Peça que entrega mensagens por um canal (e-mail, WhatsApp) | O banco/meio de pagamento usado para cada remessa |
| **LLM** | Modelo de linguagem (aqui o Ollama) que redige o resumo | Analista que escreve o comentário; os números vêm do sistema, não dele |
| **Blueprint** | Um tipo de agente pronto (ex.: 3.1 Relatório semanal) | Um produto do portfólio |
| **Sprint** | Bloco curto de trabalho com objetivo definido | Um ciclo de fechamento |
| **Dívida técnica** | Atalho que funciona hoje mas custa mais depois | Passivo com juros: quanto mais demora, mais caro quitar |
| **Dump / backup** | Cópia do banco num arquivo | Cópia de segurança dos livros fechados |
| **Skill** | Receita escrita que o agente segue para uma tarefa | Procedimento operacional padrão (POP) |
| **AGENTS.md** | Regras que todo agente de código deve seguir | Manual de políticas contábeis |
| **Chat interno** | Conversa autenticada dentro do app, ligada ao workspace e ao histórico de ações | Mesa de atendimento interno com protocolo |
| **PWA** | Site responsivo que pode ser instalado como app no celular | Uma agência acessível sem abrir uma nova filial física |
| **Cartão de confirmação** | Campos extraídos da conversa que o usuário precisa confirmar antes de virar registro | Ordem de pagamento apresentada para conferência antes da liquidação |
