---
name: testar
description: Roda a suíte de testes do BPI com segurança (banco descartável `_test`, integrações Ollama/Mailpit) e interpreta as falhas. Use antes de qualquer commit, depois de mudar código, ou quando pedirem "roda os testes", "a suíte passa?", "valida isso".
---

# Testar o BPI

## Pré-requisitos (confira antes de rodar)

1. **Postgres de testes no ar.** `pg_isready -h 127.0.0.1 -p 5433`. Se não responder, suba conforme
   a skill `ambiente-local`. Depois de reiniciar a máquina, nada sobe sozinho.
2. **Banco descartável.** `BPI_TEST_DATABASE_URL` precisa terminar em `_test`: o schema é derrubado e
   recriado a cada teste. **Nunca** aponte para o banco `bpi` (o da demo).
3. **Usuário certo.** Rode como o dono do projeto, não como root (arquivos criados por root quebram
   o `.venv`, o `.pytest_cache` e os dumps).

## Comandos

```bash
cd bpi && . .venv/bin/activate
export BPI_TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:5433/bpi_test

pytest -q                                   # rápida: integrações puladas (2 skipped)
BPI_OLLAMA_TEST=1 BPI_MAILPIT_TEST=1 pytest -q   # completa, antes de commit/PR
pytest -q tests/test_conventions.py         # só as convenções (não precisa de banco)
pytest -q -k devolver                       # um assunto
```

## Lendo o resultado

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| Quase tudo em `ERROR` com `OperationalError`/`connection refused` | Postgres parado | subir o Postgres; não é bug |
| `test_integracao_mailpit` falha com `assert 0 == 1` | Mailpit parado | subir o Mailpit ou rodar sem `BPI_MAILPIT_TEST` |
| Teste de Ollama falha por timeout | modelo não carregado ou Ollama parado | `ollama list`; rodar sem `BPI_OLLAMA_TEST` |
| `test_conventions` falha | nome ou e-mail fora do `AGENTS.md` | corrigir o exemplo, não a lista (salvo mudança de convenção) |
| Teste muda de resultado conforme o dia | relógio real | fixar o tempo (`sp()` do `conftest.py` ou `monkeypatch`) |

## Ao reportar

- Diga o placar exato (`N passed, M skipped/failed`) e **qual comando** rodou (com ou sem integrações).
- Falha de infraestrutura (serviço parado) é reportada como tal, separada de falha de código.
- Teste novo de correção: mostre que ele **falha no código antigo** (`git stash push -- src/`,
  roda, `git stash pop`) e passa no novo.
