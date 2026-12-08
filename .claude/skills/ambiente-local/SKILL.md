---
name: ambiente-local
description: Sobe, derruba, verifica e restaura o ambiente local do BPI (Postgres 5433, Mailpit, Ollama, web, worker, backups). Use quando algo "não responde", depois de reiniciar a máquina, antes de testar o fluxo no navegador ou ao restaurar um dump.
---

# Ambiente local

Os caminhos e senhas desta máquina estão em `../AMBIENTE.md` (fora do git). **Leia-o primeiro**;
esta skill dá a ordem e os cuidados, que valem para qualquer máquina.

## Regra de ouro: usuário certo

Rode tudo como o usuário dono do projeto, **não como root**. Processo ou arquivo criado por root
(dumps, `.venv`, logs) gera erro de permissão depois. Se a sessão estiver como root, use
`sudo -u <usuário>` (ou `su -s /bin/bash <usuário> -c '...'` onde não houver `sudo`/`runuser`).

## Diagnóstico rápido

```bash
pg_isready -h 127.0.0.1 -p 5433                       # Postgres
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8025   # Mailpit
curl -s http://127.0.0.1:11434/api/tags | head -c 200  # Ollama
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/login  # web
ps aux | grep -E '[u]vicorn|[b]pi.worker'              # web e worker
```

## Ordem para subir

1. Postgres → 2. Mailpit → 3. Ollama (opcional) → 4. web (`uvicorn bpi.web.app:app`) →
5. worker (`python -m bpi.worker`). Web e worker leem o `.env` (`set -a; . ./.env; set +a`).

Para derrubar, ordem inversa. Depois de reiniciar a máquina, **nada sobe sozinho**.

## Antes de mexer em serviço que o usuário está usando

Reiniciar web/worker derruba sessões de teste em andamento: **pergunte antes**. Subir um serviço
parado para rodar testes é seguro.

## Backup e restauração do banco da demo (`bpi`)

```bash
# backup, sempre com data no nome
pg_dump -h 127.0.0.1 -p 5433 -U postgres -Fc bpi -f ../backups/bpi-<motivo>-$(date +%Y%m%d-%H%M%S).dump
# restauração: SÓ com web e worker parados, e depois de um backup do estado atual
pg_restore -h 127.0.0.1 -p 5433 -U postgres --clean --if-exists -d bpi ../backups/<arquivo>.dump
```

Registre no `../AMBIENTE.md` o que mudou (dump novo, serviço novo, porta).
