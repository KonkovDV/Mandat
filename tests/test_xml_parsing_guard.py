"""XML в пакете разбирает только defusedxml с лимитами (``intake/xml_safety.py``).

Находка U-36 аудита: генератор синтетики читал XML через ``xml.etree.ElementTree.fromstring``. Из стандартной
библиотеки разрешены только типы и запись XML — ``Element``, ``SubElement``, ``ParseError``, ``tostring``.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from mandat.eval import synth
from mandat.intake.xml_safety import XmlRejected

ROOT = Path(__file__).resolve().parents[1]
ALLOWED_NAMES = {"Element", "SubElement", "ParseError", "tostring"}
PARSERS = ("xml", "lxml")


def _violations() -> list[str]:
    found = []
    for path in sorted((ROOT / "src" / "mandat").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                found += [f"{rel}: import {a.name}" for a in node.names if a.name.split(".")[0] in PARSERS]
            elif isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] in PARSERS:
                found += [f"{rel}: {node.module}.{a.name}" for a in node.names if a.name not in ALLOWED_NAMES]
    return found


def test_only_defusedxml_parses_xml_in_the_package():
    assert _violations() == []


def test_synthetic_xml_edit_refuses_entities():
    with pytest.raises(XmlRejected):
        synth._xml_edit(b'<!DOCTYPE x [<!ENTITY a "b">]><x a="&a;"/>', ".")
    assert b'v="1"' in synth._xml_edit(b"<x><y/></x>", "y", v="1")
