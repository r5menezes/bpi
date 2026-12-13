"""Define (ou troca) a senha de um usuário já cadastrado.

Uso (conexão de administração, com o dono das tabelas):
  python scripts/set_password.py luiza@exemplo.com.br
  python scripts/set_password.py luiza@exemplo.com.br 'senha-forte'   # evite: fica no shell history
  BPI_NEW_PASSWORD='...' python scripts/set_password.py luiza@exemplo.com.br
"""
from __future__ import annotations

import getpass
import os
import sys

from bpi.db import connect
from bpi.web.auth import set_password


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    email = sys.argv[1].strip().lower()
    password = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("BPI_NEW_PASSWORD")
    if not password:
        password = getpass.getpass("Nova senha: ")
        if password != getpass.getpass("Repita a senha: "):
            print("As senhas não coincidem.", file=sys.stderr)
            return 1
    if len(password) < 10:
        print("Use pelo menos 10 caracteres.", file=sys.stderr)
        return 1
    with connect() as conn:
        if not set_password(conn, email, password):
            print(f"Usuário não encontrado: {email}", file=sys.stderr)
            return 1
    print(f"Senha atualizada para {email}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
