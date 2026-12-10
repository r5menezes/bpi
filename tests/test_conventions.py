"""Guarda das convenções de exemplos (AGENTS.md): nomes e e-mails de pessoas.

Roda sem banco. Exceção deliberada (ex.: teste de maiúsculas no e-mail): marque a
linha com `# convencao: ok`. Se a convenção mudar, atualize AGENTS.md e as listas abaixo juntos.
"""
from __future__ import annotations

import ast
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

NOMES = {"Maria", "José", "Ana", "João", "Antônio", "Francisco", "Pedro", "Carlos", "Lucas", "Luiz",
         "Antônia", "Francisca", "Joana", "Carla", "Luiza"}
SOBRENOMES = {"Silva", "Santos", "Oliveira", "Souza", "Pereira", "Ferreira", "Lima", "Alves",
              "Rodrigues", "Costa"}
COMPOSTOS = {"Ana Maria", "Maria José", "João Pedro", "José Carlos", "Luiz Carlos", "Antônio Carlos",
             "Ana Luiza", "João Lucas", "Pedro Lucas", "Maria Antônia"}
CAIXAS_FUNCIONAIS = {"diretoria", "nao-responda"}
DOMINIOS = {"exemplo.com.br", "demo.com.br"}

# Arquivos com exemplos (código de produção fica de fora: não tem pessoas).
PY_FILES = sorted([*ROOT.glob("tests/*.py"), *ROOT.glob("scripts/*.py")])
# AGENTS.md fica de fora: mostra contraexemplos de propósito.
SKILL_FILES = sorted(ROOT.glob(".claude/skills/*/SKILL.md"))
TEXT_FILES = sorted([ROOT / "README.md", ROOT / ".env.example", *SKILL_FILES,
                     *ROOT.glob("docs/**/*.md"), *ROOT.glob("src/bpi/web/templates/*.html")])

_EMAIL_RE = re.compile(r"(?<![\w.+-])([\w.+{}-]+)@([a-z0-9-]+(?:\.[a-z0-9-]+)+)", re.IGNORECASE)
# Domínios técnicos que aparecem em URLs/IDs e não são e-mails de exemplo.
_IGNORAR_DOMINIOS = {"github.com", "bpi.local"}


def _sem_acento(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def nome_valido(nome: str) -> bool:
    # Maiúsculas/minúsculas não importam (há testes de "joão pedro" vs "João Pedro").
    partes = nome.title().split()
    if not partes:
        return False
    # Prenome simples ou composto, seguido de sobrenomes da lista.
    for corte in (2, 1):
        prenome = " ".join(partes[:corte])
        if (prenome in COMPOSTOS if corte == 2 else prenome in NOMES):
            return all(p in SOBRENOMES for p in partes[corte:])
    return False


_LOCAIS = ({_sem_acento(n) for n in NOMES} | {_sem_acento(s) for s in SOBRENOMES})


def email_valido(local: str, dominio: str) -> bool:
    if dominio.lower() not in DOMINIOS:
        return False
    if local in CAIXAS_FUNCIONAIS:
        return True
    if local != local.lower():
        return False
    return all(p in _LOCAIS for p in local.split("."))


def _emails(texto: str):
    for m in _EMAIL_RE.finditer(texto):
        local, dominio = m.group(1), m.group(2)
        # URL de banco (postgres@127.0.0.1) não é e-mail: domínio numérico é IP.
        if dominio.lower() in _IGNORAR_DOMINIOS or "{" in local or dominio.replace(".", "").isdigit():
            continue
        yield local, dominio


def _nomes_em_python(path: Path):
    """Nomes de pessoa passados nos pontos conhecidos: add_member, Entry, dicts e return_to."""
    tree = ast.parse(path.read_text(encoding="utf-8"))

    def lit(node):
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None

    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values):
                if k is not None and lit(k) in ("name", "participant_name") and lit(v):
                    yield node.lineno, lit(v)
        elif isinstance(node, ast.Call):
            fn = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if fn == "add_member" and len(node.args) >= 4 and lit(node.args[3]):
                yield node.lineno, lit(node.args[3])
            if fn in ("E", "Entry") and node.args and lit(node.args[0]):
                yield node.lineno, lit(node.args[0])
            for kw in node.keywords:
                if kw.arg == "return_to" and isinstance(kw.value, ast.List):
                    for el in kw.value.elts:
                        if lit(el):
                            yield node.lineno, lit(el)


def test_validadores():
    assert nome_valido("Maria") and nome_valido("João Pedro") and nome_valido("Maria Silva")
    assert not nome_valido("Fulano") and not nome_valido("Outro Gestor") and not nome_valido("Maria Xavier")
    assert email_valido("joao.pedro", "exemplo.com.br") and email_valido("diretoria", "demo.com.br")
    assert not email_valido("gestor", "exemplo.com.br") and not email_valido("maria", "empresa.com")


def test_nomes_de_pessoas_seguem_a_convencao():
    erros = [f"{p.relative_to(ROOT)}:{ln}: {nome!r}"
             for p in PY_FILES if p.name != Path(__file__).name
             for ln, nome in _nomes_em_python(p) if not nome_valido(nome)]
    assert not erros, "Nomes fora da convenção (veja AGENTS.md):\n" + "\n".join(erros)


def test_emails_de_exemplo_seguem_a_convencao():
    erros = []
    for p in [*PY_FILES, *TEXT_FILES]:
        if not p.exists() or p.name == Path(__file__).name:
            continue
        for n, linha in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            if "convencao: ok" in linha:
                continue
            for local, dominio in _emails(linha):
                if not email_valido(local, dominio):
                    erros.append(f"{p.relative_to(ROOT)}:{n}: {local}@{dominio}")
    assert not erros, "E-mails fora da convenção (veja AGENTS.md):\n" + "\n".join(erros)


def _frontmatter(path: Path) -> dict[str, str]:
    texto = path.read_text(encoding="utf-8")
    if not texto.startswith("---\n"):
        return {}
    bloco = texto[4:texto.find("\n---", 4)]
    return {k.strip(): v.strip() for k, _, v in (l.partition(":") for l in bloco.splitlines()) if v}


def test_skills_bem_formadas_e_listadas_no_agents_md():
    agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert SKILL_FILES, "nenhuma skill encontrada em .claude/skills/"
    erros = []
    for p in SKILL_FILES:
        nome, fm = p.parent.name, _frontmatter(p)
        if fm.get("name") != nome:
            erros.append(f"{nome}: frontmatter 'name' deve ser {nome!r} (está {fm.get('name')!r})")
        if len(fm.get("description", "")) < 40 or "Use " not in fm.get("description", ""):
            erros.append(f"{nome}: 'description' precisa dizer o que faz e quando usar ('Use quando...')")
        if f"| `{nome}` |" not in agents:
            erros.append(f"{nome}: falta na tabela Skills do AGENTS.md")
    assert not erros, "Skills fora do padrão (veja a skill criar-skill):\n" + "\n".join(erros)
