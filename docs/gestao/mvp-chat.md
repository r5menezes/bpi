# Próxima sprint — Chat interno como porta de entrada

## Decisão de produto

O BPI terá um app web responsivo/PWA como porta de entrada conversacional.
O chat será interno ao workspace; e-mail continuará sendo um canal de saída
para diretoria, sacados e destinatários que não usam o app.

Não começaremos por WhatsApp, Slack ou Teams. Esses canais continuam como
integrações posteriores.

## Fluxo do MVP

1. O usuário abre o app e inicia um pedido.
2. Escreve em linguagem natural.
3. O agente identifica a rotina e extrai campos.
4. O app mostra um cartão com os campos entendidos.
5. O usuário confirma ou corrige.
6. O serviço existente grava o registro e executa o blueprint.
7. O book, a aprovação e o resultado aparecem no chat.
8. A saída externa continua passando por aprovação e outbox.

## Primeiro caso de uso

Começar pelo blueprint 3.3:

> “Cadastre o contrato da Silva, que vence em 30/06/2027, com aviso de 90 dias
> e reajuste pelo IPCA.”

O cartão deve mostrar fornecedor, vencimento, aviso e índice. Nada vira
registro antes de **Confirmar**.

## Escopo da sprint

### Incluído

- tabela de conversas e mensagens;
- tela `/w/{workspace_id}/chat`;
- histórico por workspace;
- cartão de confirmação;
- extração estruturada com fallback determinístico;
- confirmação e correção;
- ligação com o serviço de contratos;
- auditoria da mensagem, extração e confirmação;
- cards de aprovação e link para o book;
- testes de isolamento, confirmação e idempotência.

### Fora

- aplicativo nativo;
- voz;
- WhatsApp, Slack e Teams;
- execução sem confirmação;
- upload inteligente de PDF;
- múltiplos agentes autônomos;
- conversa pública para a diretoria.

## Critério de pronto

Luiza consegue abrir o app, escrever um pedido de cadastro, confirmar o cartão,
ver o registro criado, gerar o book, aprovar pelo fluxo existente e continuar
recebendo os e-mails normalmente. Toda a sequência aparece na auditoria.

## Risco principal

A IA pode extrair um campo errado. Mitigação: cartão explícito, confirmação
obrigatória, validação por Pydantic e nenhuma ação externa na etapa de conversa.
