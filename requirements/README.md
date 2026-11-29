# Lock-файлы зависимостей

Файлы с хешами (`--require-hashes`), общие для Python 3.11 и новее (`--universal`); CI ставит их на 3.11–3.15.

- `runtime.lock` — ядро и extra `[api]`, ставится в Docker-образ.
- `dev.lock` — всё для CI: `[dev,api,cedar,redis]` (в `dev` входит `tuf` для тестов `audit/trust.py`).
- `pip.lock` — сам pip для CI, Docker и run-demo.
- `tools.lock` — build, cyclonedx-bom, pip-audit для CI; ставится в отдельное окружение.
- `extras.lock` — ядро и необязательные extras `[api-fast,pkcs11,aws,tsa,tuf]` для операторов, которые подключают HSM, KMS, метку времени или быстрый сервер; CI проверяет его `pip-audit`.
- `build.lock` — сборочный бэкенд `setuptools` из `build.in`; пакет ставится с `--no-build-isolation`, иначе pip скачал бы бэкенд без хешей.

Пересборка после изменения `pyproject.toml`:

```bash
uv pip compile pyproject.toml --extra api --universal --python-version 3.11 --generate-hashes -o requirements/runtime.lock
uv pip compile pyproject.toml --extra dev --extra api --extra cedar --extra redis --universal --python-version 3.11 --generate-hashes -o requirements/dev.lock
uv pip compile requirements/pip.in --universal --python-version 3.11 --generate-hashes -o requirements/pip.lock
uv pip compile requirements/tools.in --universal --python-version 3.11 --generate-hashes -o requirements/tools.lock
uv pip compile requirements/build.in --universal --python-version 3.11 --generate-hashes -o requirements/build.lock
uv pip compile pyproject.toml --extra api-fast --extra pkcs11 --extra aws --extra tsa --extra tuf --universal --python-version 3.11 --generate-hashes -o requirements/extras.lock
```

Сам пакет ставится поверх без зависимостей: `pip install --no-deps --no-build-isolation -e .`. Extras оператор ставит так же, из lock-файла: `pip install --require-hashes -r requirements/extras.lock`, затем пакет с `--no-deps`.

## Обновление версий

Версии поднимаются вручную: Dependabot настроен только на уязвимости и плановых PR не открывает. Нижняя граница в `pyproject.toml` и lock-файлы меняются в одном PR, lock пересобирается командами выше, CI ставит зависимости только из lock-файлов. Для `cedarpy` версия закреплена точно, и дифференциальный тест `tests/test_cedar.py` должен пройти на новой версии.
