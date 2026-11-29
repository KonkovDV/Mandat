## Что изменено и зачем

<!-- Closes #N. Один PR — одна задача, ветка от свежего main. -->

## Проверки

- [ ] `ruff check`, `ruff format --check`, `mypy`, `pytest --cov=mandat` проходят (на Windows без WSL — затронутые тесты, полное доказательство — CI)
- [ ] Новое поведение закреплено тестом, и откат правки его валит
- [ ] Числа и формулировки сверены (`python scripts/lint_claims.py`), ссылки целы (`python scripts/check_links.py`)
- [ ] Правка в `src`, `tests`, `scripts`, `examples`, `policies`, `requirements` или `pyproject.toml`: `python scripts/build_evidence.py --verify-source` проходит
- [ ] Изменение правил: указаны норма и тест, статус `draft` не менялся без юриста
- [ ] Нет секретов, ключей и реальных ПДн в коде, тестах и примерах

## Риски и откат
