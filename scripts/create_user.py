"""Cria um usuário com senha e o vincula a um workspace.

Exemplos:
  python scripts/create_user.py luiza@exemplo.com.br "Luiza" --workspace "Empresa Demo" --role gestor
  python scripts/create_user.py ana@exemplo.com.br "Ana" --workspace-id <uuid> --role operador

A senha vem de BPI_NEW_PASSWORD ou é pedida no terminal.
"""
from __future__ import annotations

import argparse
import getpass
import os

from bpi.core.workspaces import ROLES, add_member, create_workspace
from bpi.db import connect
from bpi.web.auth import set_password


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("email")
    parser.add_argument("name")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--workspace-id", help="UUID de um workspace existente")
    group.add_argument("--workspace", help="Nome de um novo workspace")
    parser.add_argument("--role", default="gestor", choices=ROLES)
    args = parser.parse_args()

    password = os.environ.get("BPI_NEW_PASSWORD")
    if not password:
        password = getpass.getpass("Senha (mín. 10 caracteres): ")
        if password != getpass.getpass("Repita a senha: "):
            print("As senhas não coincidem.")
            return 1
    if len(password) < 10:
        print("Use pelo menos 10 caracteres.")
        return 1

    with connect() as conn:
        ws = args.workspace_id or create_workspace(conn, args.workspace)
        add_member(conn, ws, args.email, args.name, args.role)
        if not set_password(conn, args.email, password):
            print("Falha ao definir a senha.")
            return 1

    print(f"Usuário {args.email} criado/atualizado no workspace {ws} como {args.role}.")
    print(f"Login: /login?next=/w/{ws}/approvals")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
