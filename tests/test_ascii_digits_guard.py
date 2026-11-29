"""Цифры на входе — только ASCII: новый ``\\d`` или ``isdigit`` в проверке входа не пройдёт CI.

Статическая проверка по AST модулей ``src/mandat``, как ``tests/test_llm_chokepoint.py``:

* строковые константы с классами ``\\d``, ``\\D``, ``\\w``, ``\\W`` — шаблоны регулярных выражений и схем. В Python и
  в pydantic эти классы понимают цифры Юникода: «٣» и «３» для них цифры, а ИНН из них не найдётся ни в одном реестре.
  Цифры в проверке входа пишутся ``[0-9]``; шаблон с флагом ``re.ASCII`` или ``(?a)`` тоже годится;
* вызовы ``str.isdigit``, ``str.isdecimal``, ``str.isnumeric`` — вместо них ``domain.identifiers.ascii_digits``.

Исключения — свободный текст, где шире значит строже: маска номеров в журнале сервера, поиск ПДн и ФИО перед моделью,
шлюз пояснения модели, разбор слов устава. Каждое исключение названо модулем и именем, а список держится актуальным.
Строки документации не проверяются: упоминание ``\\d`` в тексте — не шаблон.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "mandat"
# Класс символов регулярного выражения, который понимает Юникод: \d, \D, \w, \W, но не экранированный «\\d».
UNICODE_CLASS = re.compile(r"(?<!\\)(?:\\\\)*\\[dDwW]")
DIGIT_METHODS = {"isdigit", "isdecimal", "isnumeric"}
REGEX_FUNCTIONS = {"compile", "match", "fullmatch", "search", "findall", "finditer", "sub", "subn", "split"}
WIDER_IS_STRICTER = "свободный текст: шире — значит строже"
# Модули, где весь поиск идёт по свободному тексту: цифры и буквы любой записи тоже должны находиться.
FREE_TEXT_MODULES = {
    "src/mandat/advisory/consistency.py": "сверка вида и суммы факта модели с цитатой устава: разбор свободного текста",
    "src/mandat/privacy/pii.py": "поиск и замена ПДн в тексте устава перед моделью: маскируется и номер из «٣» и «３»",
    "src/mandat/privacy/names.py": "поиск ФИО в тексте устава: граница слова по \\w",
    "src/mandat/privacy/unknown_names.py": "поиск незнакомых ФИО: класс букв [^\\W\\d_]",
}
# Отдельные шаблоны свободного текста в остальных модулях: (модуль, имя) → почему здесь нужен класс Юникода.
FREE_TEXT_PATTERNS = {
    ("src/mandat/api/app.py", "_DIGITS"): "маска номеров в журнале сервера прячет и номер из арабских цифр",
    ("src/mandat/advisory/explainer.py", "_DATE"): "шлюз пояснения: дата модели любой записью сверяется с фактами",
    ("src/mandat/advisory/explainer.py", "_NUMBER"): "шлюз пояснения: число модели любой записью сверяется с фактами",
    ("src/mandat/advisory/explainer.py", "_NEGATED"): "язык разрешения в тексте модели: окончания слов по \\w",
    ("src/mandat/advisory/explainer.py", "_PERMISSION"): "язык разрешения в тексте модели: окончания слов по \\w",
    ("src/mandat/advisory/explainer.py", "_NOT_CONFIRMING"): "отрицание и требование подтверждения в тексте модели: "
    "окончания слов по \\w",
    ("src/mandat/intake/charter.py", "_WORD"): "слова устава для поиска ограничений",
    ("src/mandat/intake/charter.py", "_RANGE_LOW"): "граница слова «от» в тексте устава",
    ("src/mandat/domain/identifiers.py", "comparable_name"): "ФИО — свободный текст: цифра любой записи остаётся "
    "частью слова и даёт расхождение ФИО",
}


def _docstrings(tree: ast.AST) -> set[int]:
    ids = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr):
            if isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
                ids.add(id(body[0].value))
    return ids


def _owner(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> str:
    """Имя, под которым живёт узел: функция, класс или переменная модуля; вложенные — через точку."""
    names: list[str] = []
    while node in parents:
        node = parents[node]
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            names.append(node.name)
        elif isinstance(node, ast.Assign | ast.AnnAssign) and isinstance(parents.get(node), ast.Module | ast.ClassDef):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names.append(",".join(ast.unparse(t) for t in targets))
    return ".".join(reversed(names)) or "<module>"


def _ascii_flagged(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    """Шаблон с флагом ``re.ASCII`` (``re.A``) в вызове ``re.*`` или с ``(?a)`` в начале: классы только ASCII."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("(?a"):
        return True
    while node in parents:
        node = parents[node]
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in REGEX_FUNCTIONS:
                flags = [*node.args[1:], *(k.value for k in node.keywords)]
                return any(
                    isinstance(n, ast.Attribute) and n.attr in {"ASCII", "A"} for f in flags for n in ast.walk(f)
                )
            return False
    return False


def findings(source: str, rel: str) -> list[tuple[str, str, str]]:
    """(модуль, имя, что найдено) для одного модуля; ``rel`` — путь от корня репозитория."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    docs = _docstrings(tree)
    out: set[tuple[str, str, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docs:
            found = UNICODE_CLASS.search(node.value)
            if found and not _ascii_flagged(node, parents):
                out.add((rel, _owner(node, parents), found.group()[-2:]))
        if isinstance(node, ast.Attribute) and node.attr in DIGIT_METHODS:
            out.add((rel, _owner(node, parents), f".{node.attr}()"))
    return sorted(out)


def violations(source: str, rel: str) -> list[str]:
    if rel in FREE_TEXT_MODULES:
        return []
    return [
        f"{path}: {name} — {what}: цифры на входе пишутся [0-9] или через ascii_digits"
        for path, name, what in findings(source, rel)
        if (path, name) not in FREE_TEXT_PATTERNS
    ]


def _modules() -> list[Path]:
    return sorted(PACKAGE.rglob("*.py"))


def _rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def test_input_checks_take_ascii_digits_only():
    found = [v for p in _modules() for v in violations(p.read_text(encoding="utf-8"), _rel(p))]
    assert found == []


def test_free_text_exceptions_are_current():
    """Шаблон убрали или переписали на [0-9] — исключение уходит из списка, чтобы список не разрастался."""
    seen = {(path, name) for p in _modules() for path, name, _ in findings(p.read_text(encoding="utf-8"), _rel(p))}
    assert set(FREE_TEXT_PATTERNS) <= seen, set(FREE_TEXT_PATTERNS) - seen
    assert {path for path, _ in seen} >= set(FREE_TEXT_MODULES)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ('INN = re.compile(r"\\d{10}")', "INN — \\d"),
        ('class Body(BaseModel):\n    day: str = Field(pattern=r"^\\d{4}-\\d{2}-\\d{2}$")', "Body.day — \\d"),
        ("def ok(raw):\n    return raw.isdigit()", "ok — .isdigit()"),
        ("def ok(raw):\n    return raw.isdecimal()", "ok — .isdecimal()"),
        ("CODE = re.compile(r'[\\w-]+')", "CODE — \\w"),
        ("ONLY = re.sub(r'\\D', '', text)", "ONLY — \\D"),
        ('NUM = re.compile(r"\\d+", re.IGNORECASE)', "NUM — \\d"),
        ('SCHEMA = {"pattern": "^\\\\d{13}$"}', "SCHEMA — \\d"),
        ("def f(x):\n    return list(filter(str.isnumeric, x))", "f — .isnumeric()"),
    ],
)
def test_scanner_catches(source, expected):
    assert any(expected in v for v in violations(source, "src/mandat/new_module.py")), violations(
        source, "src/mandat/new_module.py"
    )


@pytest.mark.parametrize(
    "source",
    [
        'INN = re.compile(r"[0-9]{10}([0-9]{2})?")',
        'NUM = re.compile(r"\\d+", re.ASCII)',
        'NUM = re.compile(r"\\d+", flags=re.I | re.A)',
        'NUM = re.compile(r"(?a)\\d+")',
        'def f():\n    """Цифры \\\\d здесь не нужны: [0-9]."""\n    return 1',
        'LITERAL = re.compile(r"\\\\d")',
        "from mandat.domain.identifiers import ascii_digits\nok = ascii_digits('12')",
    ],
)
def test_scanner_has_no_false_positives(source):
    assert violations(source, "src/mandat/new_module.py") == []


def test_free_text_modules_still_see_unicode_digits():
    """Исключения не прячут проверку входа: в свободном тексте класс Юникода действительно находит «٣»."""
    from mandat.advisory.explainer import numbers_in
    from mandat.api.app import scrub

    assert numbers_in("порог ٣٠٠ ٠٠٠ ₽") == {"300", "0"}
    assert "<num>" in scrub("ИНН ７７０７０８３８９３")
