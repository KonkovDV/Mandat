"""Контрольные суммы российских идентификаторов. Без сетевых вызовов.

ИНН: алгоритм контрольного числа ФНС (весовые коэффициенты, mod 11 mod 10).
ОГРН: первые 12 цифр mod 11 mod 10; ОГРНИП: первые 14 цифр mod 13 mod 10.
СНИЛС: сумма цифр с весами 9..1; проверяется для номеров больше 001-001-998.
КПП: только структура (4 цифры, 2 символа причины, 3 цифры), контрольного числа нет.

Цифры только ASCII. ``str.isdigit`` и класс цифр в регулярных выражениях Python пропускают
арабские, полноширинные и другие цифры Юникода, а ``int`` их честно переводит. Такой ИНН сошёлся бы
по контрольному числу, но не нашёлся бы ни в одном реестре по строке. Поэтому проверки входа во всём пакете
пишут цифры как ``[0-9]`` и зовут ``ascii_digits`` вместо ``isdigit``; ``tests/test_ascii_digits_guard.py``
не пропустит новый ``\\d`` или ``isdigit`` в проверке.

Генераторы ``make_*`` нужны синтетическому корпусу: они достраивают контрольный разряд.
"""

from __future__ import annotations

import re
from typing import TypeGuard

_INN10 = (2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN11 = (7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
_INN12 = (3, 7, 2, 4, 10, 3, 5, 9, 4, 6, 8)
_KPP = re.compile(r"[0-9]{4}[0-9A-Z]{2}[0-9]{3}")
_ASCII_DIGITS = re.compile(r"[0-9]+")


def _digits(value: str | None) -> str:
    return re.sub(r"[^0-9]", "", value or "")


def ascii_digits(value: object) -> TypeGuard[str]:
    """Непустая строка только из цифр ASCII 0–9: вместо ``str.isdigit``, который пропускает «٣», «３» и «²»."""
    return isinstance(value, str) and _ASCII_DIGITS.fullmatch(value) is not None


def _weighted(digits: str, weights: tuple[int, ...]) -> int:
    return sum(int(d) * w for d, w in zip(digits, weights, strict=True)) % 11 % 10


def inn_valid(value: str | None) -> bool:
    if not ascii_digits(value):
        return False
    if len(value) == 10:
        return int(value[9]) == _weighted(value[:9], _INN10)
    if len(value) == 12:
        return int(value[10]) == _weighted(value[:10], _INN11) and int(value[11]) == _weighted(value[:11], _INN12)
    return False


def ogrn_valid(value: str | None) -> bool:
    if not ascii_digits(value):
        return False
    if len(value) == 13:
        return int(value[:12]) % 11 % 10 == int(value[12])
    if len(value) == 15:
        return int(value[:14]) % 13 % 10 == int(value[14])
    return False


def _snils_control(nine: str) -> int:
    total = sum(int(d) * (9 - i) for i, d in enumerate(nine))
    if total < 100:
        return total
    if total in (100, 101):
        return 0
    rest = total % 101
    return 0 if rest == 100 else rest


def snils_valid(value: str | None) -> bool:
    if not isinstance(value, str) or re.fullmatch(r"[0-9]{3}-?[0-9]{3}-?[0-9]{3}[ -]?[0-9]{2}", value.strip()) is None:
        return False
    digits = _digits(value)
    if len(digits) != 11:
        return False
    if int(digits[:9]) <= 1001998:
        return True
    return _snils_control(digits[:9]) == int(digits[9:])


def kpp_valid(value: str | None) -> bool:
    return isinstance(value, str) and _KPP.fullmatch(value) is not None


def normalize_snils(value: str | None) -> str:
    return _digits(value)


def comparable_inn(value: str | None) -> str | None:
    """ИНН для сравнения лиц: ровно 10 или 12 цифр ASCII, иначе ``None`` (сравнивать нечего)."""
    if value and re.fullmatch(r"[0-9]{10}|[0-9]{12}", value):
        return value
    return None


def comparable_snils(value: str | None) -> str | None:
    """СНИЛС для сравнения лиц: 11 цифр ASCII, допускаются только пробелы и дефисы между ними."""
    if not value or not re.fullmatch(r"[0-9 \-]+", value):
        return None
    digits = _digits(value)
    return digits if len(digits) == 11 else None


def comparable_name(value: str | None) -> str | None:
    """ФИО для сравнения лиц: слова без учёта регистра, «ё» как «е»; пробелы, дефисы и точки — разделители.

    «Петров-Водкин Пётр» и «ПЕТРОВ ВОДКИН ПЕТР» — одно ФИО. Цифра любой записи остаётся частью слова: «Иванов٣» —
    уже не «Иванов». Без букв и цифр — ``None``: сравнивать нечего.
    """
    if not value:
        return None
    words = re.findall(r"[^\W_]+", value.casefold().replace("ё", "е"))
    return " ".join(words) or None


def normalize_poa_number(value: object) -> str | None:
    """Номер МЧД для сравнения: без пробелов и фигурных скобок, в нижнем регистре.

    GUID пишут и заглавными буквами, и в скобках. Сравнение строк «как есть» прятало
    передоверие с утратой полномочий и отмену МЧД в мониторинге.
    """
    if value is None:
        return None
    text = re.sub(r"\s+", "", str(value)).strip("{}").casefold()
    return text or None


def normalize_inn(value: object) -> str | None:
    """ИНН из события: число превращается в строку, пробелы по краям убираются. Контрольное число не проверяется."""
    if value is None or isinstance(value, bool):
        return None
    text = str(value).strip()
    return text or None


def make_inn10(prefix9: str) -> str:
    return prefix9 + str(_weighted(prefix9, _INN10))


def make_inn12(prefix10: str) -> str:
    n11 = str(_weighted(prefix10, _INN11))
    n12 = str(_weighted(prefix10 + n11, _INN12))
    return prefix10 + n11 + n12


def make_ogrn(prefix12: str) -> str:
    return prefix12 + str(int(prefix12) % 11 % 10)


def make_snils(prefix9: str) -> str:
    control = _snils_control(prefix9)
    return f"{prefix9[:3]}-{prefix9[3:6]}-{prefix9[6:9]} {control:02d}"
