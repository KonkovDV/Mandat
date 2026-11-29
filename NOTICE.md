# NOTICE

«Мандат» © 2026 Коньков Дмитрий, лицензия MIT (`LICENSE`). Ниже — какой код перенесён из наших же проектов и под какими лицензиями сторонние зависимости.

## Перенесённый код

Часть модулей перенесена с изменениями из других репозиториев того же автора. Все они под MIT (проверено по GitHub 13.10.2026), построчно — в [PORTING](docs/PORTING.md):

- AeroBIM — свёртка вердикта, происхождение находок, безопасный XML, пакет правил, машина состояний разбора, псевдонимизация, клиент модели, статистика оценки;
- SynAPS-ProgramPlan — журнал решений, пояснение по фактам, реестр утверждений, `evidence.json`;
- fsp-talent — удостоверение W3C VC с подписью Ed25519, контрольное число ИНН, CI;
- OpenRebar — трассировка «норма → реализация → тест».

## Зависимости

Лицензии сверены по метаданным пакетов 29.11.2026. Рантайм — пакеты из `requirements/runtime.lock`, которые ставятся в Docker-образ: копилефта среди них нет.

| Пакет | Зачем | Лицензия |
|---|---|---|
| `defusedxml` | ядро | PSF |
| `cryptography`, `cffi`, `pycparser` | ядро | Apache-2.0 или BSD-3-Clause; MIT-0; BSD-3-Clause |
| `fastapi`, `starlette`, `pydantic`, `pydantic_core`, `annotated-types`, `annotated-doc`, `typing-inspection` | extra `api` | MIT; BSD-3-Clause у `starlette` |
| `uvicorn`, `h11`, `click`, `anyio`, `idna` | extra `api` | BSD-3-Clause; MIT у `h11` и `anyio` |
| `typing_extensions` | extra `api` | PSF-2.0 |
| `opentelemetry-api` | extra `api` | Apache-2.0 |
| `redis` | extra `redis` | MIT |
| `cedarpy` | extra `cedar`, только тесты | Apache-2.0 (в метаданных пакета лицензия не указана, файл `LICENSE` в пакете — Apache-2.0) |
| `pytest`, `ruff`, `mypy` | разработка | MIT |
| `httpx`, `fakeredis` | разработка | BSD-3-Clause |

Только для разработки и сборки, в поставку не входят:

- `certifi`, `hypothesis`, `pathspec` — MPL-2.0, копилефт на уровне файла: код этих пакетов не меняется и не распространяется;
- в сборке презентации `jszip` распространяется под двойной лицензией «MIT или GPL-3.0-or-later», выбрана MIT;
- `sharp` — Apache-2.0, его `@img/sharp-libvips-*` — LGPL-3.0-or-later с динамическим подключением.

Дерево Меркла построено по RFC 6962 и RFC 9162, списки статусов — по W3C Bitstring Status List v1.0.

## Шрифты консоли стенда

`src/mandat/console/static/` несёт WOFF2 шрифтов сайта: Golos Text, Manrope и Cormorant Garamond — SIL Open Font
License 1.1, тексты лицензий лежат рядом (`OFL-GolosText.txt`, `OFL-Manrope.txt`, `OFL-CormorantGaramond.txt`).
Код консоли (страница, стили, скрипт) написан для проекта, сторонних библиотек в нём нет.

## Тестовые векторы

`tests/vectors/eddsa-jcs-2022/` — копия векторов `eddsa-jcs-2022` из
[w3c/vc-di-eddsa](https://github.com/w3c/vc-di-eddsa) на коммите
`13e7070534d1ba1c2987cb26bfb1535e0f15bb72`, без правок. Лицензия — W3C Software and
Document License, текст в `tests/vectors/eddsa-jcs-2022/LICENSE.md`.

This repository includes material copied from Data Integrity EdDSA Cryptosuites
(https://github.com/w3c/vc-di-eddsa). Copyright © 2023 World Wide Web Consortium.
https://www.w3.org/copyright/software-license-2023/
