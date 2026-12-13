"""Book: o formato de entrega final de todo blueprint.

O blueprint monta um dicionário (veja `weekly_report.logic.build_book`) com `title`,
`subtitle`, `kpis`, `status`, `summary`, `findings`, `missing`, `originals`,
`history_title`, `history` e `flow`. O mesmo modelo serve ao painel web e ao arquivo
único enviado por e-mail (sem JavaScript, sem recursos externos, abre sem login).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader

TEMPLATES = Path(__file__).resolve().parent.parent / "web" / "templates"
_env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=True, trim_blocks=True, lstrip_blocks=True)


def render(book: dict[str, Any]) -> str:
    """Arquivo HTML autônomo. Todo texto de pessoas é escapado."""
    return _env.get_template("book.html").render(book=book)
