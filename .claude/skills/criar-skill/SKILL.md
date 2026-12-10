---
name: criar-skill
description: Cria ou revisa uma skill (receita reutilizável em `.claude/skills/<nome>/SKILL.md`) seguindo o padrão do projeto BPI. Use quando o usuário quiser "transformar isso em skill", "ensinar o agente a fazer X sempre igual", criar um novo comando `/<nome>`, ou quando a mesma explicação/procedimento se repetir em várias conversas.
---

# Criar uma skill

## 1. É mesmo uma skill?

| O que você tem | Onde vai |
|---|---|
| Regra que vale **sempre** (nomes, datas, banco, git) | `AGENTS.md` (+ teste em `tests/test_conventions.py`, se der para verificar) |
| Procedimento com passos, usado **às vezes** | **skill** |
| Fato desta máquina (portas, senhas de demo, dumps) | `../AMBIENTE.md` |
| Decisão de produto ou prioridade | `docs/gestao/` (skill `gestor-projetos`) |

Se cabe em uma linha do `AGENTS.md`, não crie skill.

## 2. Entreviste antes de escrever

Pergunte ao usuário, em uma mensagem só (não mais que 4 perguntas):
1. Que tarefa a skill resolve e qual o resultado esperado?
2. Em que frases ele pediria isso? (vira a `description`)
3. Que passos já deram certo? Algum erro que não pode se repetir?
4. Quem usa: só agentes, ou também pessoas lendo o arquivo?

Se a conversa atual já fez a tarefa, extraia os passos dela em vez de perguntar.

## 3. Estrutura

```
.claude/skills/<nome-em-kebab-case>/
  SKILL.md          # obrigatório, até ~150 linhas
  referencia.md     # opcional: detalhe longo, carregado só quando o SKILL.md mandar ler
  scripts/          # opcional: script determinístico em vez de passos manuais repetitivos
```

Modelo do `SKILL.md`:

```markdown
---
name: <igual ao nome da pasta>
description: <O que faz, em uma frase>. Use quando <gatilhos concretos, com frases que o usuário diria>.
---

# <Título>

## Quando não usar      (opcional, se houver confusão com outra skill)
## Passos               (numerados, com comandos exatos e arquivos reais do projeto)
## Erros comuns         (tabela sintoma → causa → o que fazer)
## Como reportar        (o que o agente deve mostrar ao usuário no fim)
```

## 4. Boas práticas

- **A `description` é o que faz a skill ser escolhida.** Diga o que faz e quando usar, com
  palavras do usuário ("roda os testes", "nova tabela"). Sem ela clara, a skill nunca é acionada.
- Aponte para arquivos do projeto (`src/...`, `migrations/002_...`) em vez de copiar código: cópia
  envelhece. Copie só o trecho mínimo de um padrão.
- Imperativo e direto ("Rode", "Confira"), PT-BR. Explique o **porquê** de regras não óbvias.
- Exemplos seguem o `AGENTS.md` (elenco, e-mails, datas). O teste de convenções verifica.
- Nada de segredo, senha ou caminho pessoal; isso fica em `../AMBIENTE.md`.
- Ação arriscada (apagar, restaurar, reiniciar serviço, publicar) exige confirmação explícita
  do usuário na skill.

## 5. Registrar e validar

1. Adicione a skill à tabela **Skills** do `AGENTS.md` (outros agentes, como Codex e Cursor,
   descobrem por ali e leem o `SKILL.md` como texto).
2. `pytest -q tests/test_conventions.py`: verifica frontmatter, nome igual à pasta, registro no
   `AGENTS.md` e e-mails de exemplo.
3. Teste de verdade: numa conversa nova, faça o pedido com as palavras do usuário (sem citar a
   skill) e veja se ela é acionada e se o resultado sai certo. Ajuste a `description` se não for.
4. Revisando uma skill existente: corrija o que deu errado no uso real; não reescreva o que funciona.

> Para skills fora deste projeto ou com avaliação automatizada (evals, comparação de versões), o
> Claude Code tem a skill oficial `skill-creator` da Anthropic; esta aqui é a versão enxuta com as
> regras do BPI.
