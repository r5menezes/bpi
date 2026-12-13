# Conceito do BPI

Rascunho de 11/12/2026, para validação do dono. Escrito para qualquer pessoa entender o produto sem
saber de tecnologia. Quando o dono aprovar, vira decisão em `DECISOES.md`.

## Em uma frase

O BPI é a **equipe de agentes do gestor que faz de tudo** numa pequena empresa brasileira: roda as
rotinas de finanças, contabilidade, RH, TI e marketing que hoje vivem em planilhas, entrega um
**book** em português e **não envia nada sem a aprovação do gestor**.

## Para quem

O operador da pequena empresa que acumula funções. Ele é o gestor financeiro que também cuida de
contratos de TI, contratações e prestação de contas, e atualiza tudo à mão, em várias planilhas.
Não é o cliente final da empresa, nem o departamento de TI.

## O problema que resolve

Rotinas repetitivas, espalhadas e dependentes de memória: o contrato que renova sozinho com
reajuste, a cobrança que ninguém lembrou, o relatório da diretoria montado na sexta à noite. O custo
não é a tarefa em si, é o **atraso e o esquecimento**.

## O que o BPI é e o que não é

| O BPI é | O BPI não é |
|---|---|
| Uma camada de rotinas **por cima** do que a empresa já usa (planilhas, ERP, e-mail) | Um ERP: não guarda a contabilidade nem substitui o sistema de gestão |
| Interno: trabalha para o gestor e a equipe | Atendimento ao cliente final (chat ou voz com quem compra) |
| Rotina agendada ou por evento, com entrega pronta | Um chat em que alguém precisa abrir a conversa e pedir |
| Feito para o contexto brasileiro (prazos, índices, tributos, PT-BR, horário de Brasília) | Uma plataforma genérica em inglês e em dólar |
| Com aprovação humana e registro que não se apaga | Um robô que age sozinho |

**Por que não é um ERP:** o mercado de sistemas de gestão está saturado e resolvido, de soluções
baratas às de grande porte. O BPI usa os dados que a empresa já tem, em qualquer um deles, e cuida
do que sobra entre os sistemas: a rotina, o prazo, o aviso e a decisão. Se o BPI começar a guardar
o livro-razão da empresa, saiu do conceito.

## O que é um blueprint

Um blueprint é **uma rotina pronta e instalável**. Tem cinco partes:

1. **Gatilho:** o que o acorda (um dia e hora, ou um evento, como "faltam 90 dias para o vencimento").
2. **Rotina:** o que ele faz (reúne dados, cruza com a regra, pergunta às pessoas que precisam responder).
3. **Book:** o que entrega, no formato único do BPI (indicadores, achados com fonte, histórico, fluxo).
4. **Aprovação:** o que só acontece depois do "sim" do gestor (enviar e-mail, avisar fornecedor, publicar para a diretoria).
5. **Conversa de configuração:** o que muda de uma empresa para outra (quem aprova, qual fonte, quais prazos) é combinado **conversando**, não preenchendo formulário. O agente propõe, o gestor confirma (ver "A conversa como entrada").

Os dados da empresa **não** fazem parte do blueprint. Ele é a receita, e cada empresa traz os seus ingredientes.

## A conversa como entrada

O formulário foi descartado como porta de entrada: ele joga fora o que o chat já guarda bem, que é o
pedido, o histórico e o contexto ("na renovação passada negociamos 8%"). Mas conversa solta também
não basta, porque não se audita nem se calcula prazo em cima dela. Por isso o BPI separa três camadas:

| Camada | Função | Quem faz |
|---|---|---|
| **Conversa** | Entrada e contexto: o gestor pede, explica, corrige; o histórico fica | gestor e agente |
| **Registro** | O que a conversa virou, em campos (fornecedor, valor, vencimento, índice...), com origem e data | o agente propõe, o gestor **confirma** |
| **Rotina** | Gatilho, regra, book e aprovação rodando sobre os registros | o motor, com cálculo e prazo em regra fixa, nunca no palpite da IA |

Regras:
- A IA **extrai** da conversa e **redige**; quem calcula número, prazo e data é regra programada.
- Nada vira registro sem confirmação do gestor (um cartão com os campos entendidos: "é isso?").
- A mesma rotina aceita duas portas de entrada: dizer no chat, ou ler uma fonte agendada (planilha, sistema). As duas viram o mesmo registro.
- O histórico da conversa é contexto, não é o livro-razão: o que vale para auditoria é o registro e o log.

## Exemplo completo: contrato de TI

- **Gatilho:** toda segunda às 08:00, e também quando faltarem 90, 60 e 30 dias para o fim do aviso.
- **Rotina:** lê a lista de contratos, calcula o novo valor com o índice de reajuste previsto no contrato e compara com a alternativa cadastrada.
- **Book:** contratos que vencem, quanto vai custar cada renovação, o que mudou desde a semana passada, com a origem de cada número.
- **Aprovação:** Luiza (gestora) decide se enviamos o aviso de não renovação. Só depois do "sim" o e-mail sai, e o envio fica registrado.
- **Conversa de configuração:** Luiza escreve no chat "o contrato do fornecedor de TI vence em 30/06/2027, reajuste pelo IPCA, aviso de 90 dias". O agente devolve um cartão com os campos entendidos (fornecedor, vencimento, índice, prazo de aviso) e ela confirma. Meses depois, o histórico ainda mostra o que foi combinado.

Depois da confirmação, a rotina roda sozinha e traz a decisão pronta.

## Por que não basta um prompt, um agendamento e uma skill de finanças

Teste honesto de valor. Um gestor técnico, usando um assistente de IA com agendamento e uma skill de
finanças, já resolve sozinho boa parte do dia a dia: perguntar como funciona uma transferência,
montar um relatório, lembrar um prazo. Para esse perfil, o BPI **não** acrescenta muito, e a
própria plataforma do assistente tende a absorver essas funções.

O que um prompt, um agendamento e uma skill **não** entregam:

1. **Outras pessoas no fluxo.** Pedir a Maria, ao José e à Ana o status da semana, saber quem respondeu, cobrar quem atrasou e consolidar. O assistente pessoal conversa com uma pessoa.
2. **Estado e prazo fora da sessão.** Cada rodada com situação (pendente, devolvida, aprovada, publicada), prazos e carência, rodando com o computador do gestor desligado.
3. **Controle.** Quem aprovou o quê e quando, em registro que não se apaga, e nenhuma ação externa sem aprovação.
4. **Entrega a quem não tem conta.** O book chega à diretoria por e-mail e abre sem login.
5. **Quem não vai montar nada disso.** O gestor de pequena empresa não vai escrever prompt, skill nem agendamento. Ele quer a rotina pronta, em português, que pergunta o necessário e entrega.

Conclusão: o público do BPI é o gestor que **não** monta o próprio sistema de agentes, e o valor
está em equipe + prazo + aprovação + entrega, não em responder perguntas. Responder "como faço
uma transferência" qualquer assistente faz; o BPI começa onde a resposta vira tarefa com dono,
prazo e aprovação.

## O que diferencia

Quase todo mundo hoje oferece "agentes" que se plugam a qualquer modelo de IA, então o modelo
não é o diferencial. O BPI se diferencia em quatro pontos:

1. **Rotinas prontas para o Brasil**, escritas por quem vive o problema (finanças de empresa pequena).
2. **Controle:** aprovação antes de toda ação externa e histórico que não se altera, como o controle interno do fechamento.
3. **Entrega padronizada:** o book, que a diretoria abre sem login.
4. **Pessoas e agentes no mesmo fluxo:** o agente pergunta a quem precisa responder, recolhe as respostas e leva a decisão ao gestor.

## Riscos a assumir de olhos abertos

- **Propriedade intelectual:** o catálogo de blueprints do mapeamento nasceu da galeria pública do Bolter. Nomes e textos devem ser nossos antes de qualquer venda; decisão do dono, idealmente com orientação jurídica.
- **Tese ainda não validada:** "o mercado não tem" não prova "alguém paga". A validação é um piloto com uma ou duas empresas reais e um blueprint de cada vez.
- **Concorrência por camadas:** plataformas de agentes e automação (nacionais e estrangeiras) podem oferecer o mesmo; a vantagem está no conteúdo de finanças e na confiança, não na tecnologia.
- **Dados de terceiros:** contratos e cobranças envolvem dados pessoais; o piloto exige atenção à LGPD.

## O que isso muda no roadmap

- **A S3 está em espera** até o conceito fechar. Hipótese de S3: extrair o motor do relatório semanal (hoje o fluxo está escrito só para ele) e passar a aceitar duas entradas, conversa e fonte agendada.
- O relatório semanal vira a primeira "ficha" de blueprint; o segundo candidato é o **contrato de TI**, ainda não decidido.
- Dados de exemplo sempre fictícios; contrato real só anonimizado, e dado real só em ambiente controlado pelo dono.
- Fora do escopo, sem exceção: contabilidade própria, emissão de nota, conciliação como sistema de registro. Tudo isso é papel do ERP.

## Pendências para o dono

1. ~~A frase de uma linha está certa?~~ Aprovada em 11/12/2026.
2. Falta fechar a camada de conversa: como o agente propõe o registro e o gestor confirma (cartão no chat, por e-mail, no painel?).
3. Contrato de TI como segundo blueprint, ou outro? Decidir só depois do item 2.
