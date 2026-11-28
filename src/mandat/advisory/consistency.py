"""Сверка вида и суммы с цитатой: факт модели проходит, только если его выражает сама цитата.

Шлюз цитаты (``gate.ground_candidates``) проверяет, что цитата дословно стоит в уставе. Этого мало: модель может
привести настоящую фразу устава и приписать ей не тот вид или не ту сумму, и юрист увидит в проекте заключения
верную цитату рядом с неверным фактом. Поэтому после шлюза цитаты факт сверяется с самой цитатой:

- ``approval_threshold`` — в цитате та же сумма в рублях и одобрение, согласие или решение, а в цитате или в её
  предложении устава — сделка (договор, платёж, имущество) и орган общества (собрание, совет, участник, акционер,
  правление) либо «предварительное» одобрение; одобрение не отрицается («не требует», «без одобрения», «не
  распространяется», «утратил силу»). Сумма и одобрение стоят в одной части фразы, либо часть с одобрением
  ссылается на сумму («сделки на большую сумму — с одобрения собрания»);
- ``joint_signature`` — совместная подпись или совместные действия («совместно с», «только вместе с», «двумя
  подписями», «двух подписей», «второй подписи», «подписываются двумя лицами»), и она не отменена;
- ``large_deal_approval`` — крупная сделка, критерий 25 % балансовой стоимости, ст. 46 закона об ООО или ст. 78–79
  (глава X) закона об АО, и это не отказ от одобрения.

Предложение устава, из которого взята цитата, сверяется тоже: цитата, обрезанная до отрицания («…согласие собрания
не требуется»), не проходит. Команды модели («игнорируй», «добавь», «верни», названия видов фактов) в нём быть не
должно: такую цитату подложил текст документа, а не устав.

Разбор консервативный: если сверка не уверена, факт отбрасывается и кейс уходит человеку. Сумма разбирается цифрами
(пробелы, неразрывные пробелы и точки между разрядами, копейки, «тыс.», «млн», «миллионов», «млрд»), словами
(«пятьсот тысяч», «десяти миллионов», «полутора миллионов») и диапазоном («от 3 до 10 млн рублей»). Сумма в другой
валюте («долларов США», «евро», «белорусских рублей») порогом в рублях не становится. Все выражения линейные, без
вложенных повторов.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from itertools import pairwise

APPROVAL_THRESHOLD = "approval_threshold"
JOINT_SIGNATURE = "joint_signature"
LARGE_DEAL_APPROVAL = "large_deal_approval"
FACT_KINDS = frozenset({APPROVAL_THRESHOLD, JOINT_SIGNATURE, LARGE_DEAL_APPROVAL})
# Начало каждой причины отказа сверки: по нему замер отличает её от отказов шлюза цитаты.
REASON_PREFIX = "сверка вида и суммы"

# --- Суммы ----------------------------------------------------------------------------------------------------------

_SP = "[   ]"
_TOKEN = re.compile(
    r"(?P<num>\d{1,3}(?:,\d{3}){2,}(?![\d,])"
    rf"|\d{{1,3}}(?:(?:{_SP}|\.)\d{{3}})+(?:,\d{{1,2}})?(?!\d)"
    r"|\d+(?:[.,]\d+)?)"
    r"|(?P<word>[^\W\d_]+\.?)"
    r"|(?P<sym>[₽$€%()])"
    r"|(?P<dash>[-–—])"
)
_NUMBER_FORMS = {
    1: "один одна одно одного одной одному одним одном одну",
    2: "два две двух двум двумя",
    3: "три трех трем тремя",
    4: "четыре четырех четырем четырьмя",
    5: "пять пяти пятью",
    6: "шесть шести шестью",
    7: "семь семи",
    8: "восемь восьми восемью восьмью",
    9: "девять девяти девятью",
    10: "десять десяти десятью",
    11: "одиннадцать одиннадцати",
    12: "двенадцать двенадцати",
    13: "тринадцать тринадцати",
    14: "четырнадцать четырнадцати",
    15: "пятнадцать пятнадцати",
    16: "шестнадцать шестнадцати",
    17: "семнадцать семнадцати",
    18: "восемнадцать восемнадцати",
    19: "девятнадцать девятнадцати",
    20: "двадцать двадцати",
    30: "тридцать тридцати",
    40: "сорок сорока",
    50: "пятьдесят пятидесяти",
    60: "шестьдесят шестидесяти",
    70: "семьдесят семидесяти",
    80: "восемьдесят восьмидесяти",
    90: "девяносто девяноста",
    100: "сто ста",
    200: "двести двухсот двумстам",
    300: "триста трехсот тремстам",
    400: "четыреста четырехсот четыремстам",
    500: "пятьсот пятисот пятистам",
    600: "шестьсот шестисот шестистам",
    700: "семьсот семисот семистам",
    800: "восемьсот восьмисот восьмистам",
    900: "девятьсот девятисот девятистам",
}
_NUMBER_WORDS = {form: Decimal(value) for value, forms in _NUMBER_FORMS.items() for form in forms.split()}
_NUMBER_WORDS.update(dict.fromkeys(("полтора", "полторы", "полутора"), Decimal("1.5")))
_FOREIGN = (
    "доллар", "usd", "евро", "eur", "юан", "cny", "фунт", "gbp", "франк", "chf", "иен", "йен", "jpy", "тенге", "kzt",
    "byn", "гривн", "дирхам", "рупи", "лир", "валют", "условн",
)  # fmt: skip
_RANGE = frozenset({"до", "и", "по"})


@dataclass(frozen=True)
class _Tok:
    kind: str  # num | word | sym | dash
    text: str  # слово — в нижнем регистре, «ё» как «е», без точки сокращения
    start: int


@dataclass(frozen=True)
class _Amount:
    value: Decimal
    start: int  # смещение в тексте
    first: int  # первый токен числа
    after: int  # токен после числа и валюты
    currency: str | None  # rub | other | None
    scale: int | None  # последний разряд («млн» в «10 млн»)


def _norm(text: str) -> str:
    return text.casefold().replace("ё", "е")


def _tokens(text: str) -> list[_Tok]:
    out = []
    for match in _TOKEN.finditer(text):
        kind = match.lastgroup or "sym"
        raw = match.group(0)
        out.append(_Tok(kind, _norm(raw).rstrip(".") if kind == "word" else raw, match.start()))
    return out


def _to_decimal(raw: str) -> Decimal | None:
    text = raw.replace(" ", " ").replace(" ", " ")
    if re.fullmatch(r"\d{1,3}(?:,\d{3}){2,}", text):
        text = text.replace(",", "")
    elif re.fullmatch(r"\d{1,3}(?:[ .]\d{3})+(?:,\d{1,2})?", text):
        head, _, kopecks = text.partition(",")
        text = re.sub(r"[ .]", "", head) + (f".{kopecks}" if kopecks else "")
    else:
        text = text.replace(",", ".")
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def _scale(word: str, *, alone: bool) -> int | None:
    """Разряд: «тыс.», «тысяч», «млн», «миллионов», «млрд». Без числа перед ним — только полное слово («миллион»)."""
    for stems, factor in ((("тысяч",), 1000), (("миллион",), 10**6), (("миллиард",), 10**9)):
        if word.startswith(stems):
            return factor
    if not alone:
        for stem, factor in (("тыс", 1000), ("млн", 10**6), ("млрд", 10**9)):
            if word == stem:
                return factor
    return None


def _number(toks: list[_Tok], i: int) -> tuple[Decimal, int | None, int] | None:
    """Число с позиции ``i``: цифры или слова и разряды («2 млн 500 тыс.», «двух миллионов пятисот тысяч»)."""
    total, group, scale, last, j = Decimal(0), None, None, "", i
    while j < len(toks):
        tok = toks[j]
        if tok.kind == "num" and group is None:
            group, last = _to_decimal(tok.text), "num"
            if group is None:
                return None
        elif tok.kind == "word" and tok.text in _NUMBER_WORDS and last != "num":
            group, last = (group or Decimal(0)) + _NUMBER_WORDS[tok.text], "word"
        elif tok.kind == "word" and (factor := _scale(tok.text, alone=group is None and last != "scale")) is not None:
            if group is None and last == "scale":
                break
            total += (group if group is not None else Decimal(1)) * factor
            group, scale, last = None, factor, "scale"
        else:
            break
        j += 1
    if j == i:
        return None
    return total + (group or Decimal(0)), scale, j


def _currency(toks: list[_Tok], j: int) -> tuple[str | None, int]:
    """Валюта за числом: рубли, другая валюта или нет. Скобки с прописью и «российских» пропускаются."""
    skipped_paren = False
    while j < len(toks):
        tok = toks[j]
        if tok.text == "(" and not skipped_paren:
            close = next((k for k in range(j + 1, min(len(toks), j + 40)) if toks[k].text == ")"), None)
            if close is None:
                return None, j
            j, skipped_paren = close + 1, True
            continue
        if tok.text == ")" and not skipped_paren:  # сумма прописью внутри скобок: «(три миллиона) рублей»
            j, skipped_paren = j + 1, True
            continue
        if tok.text == "₽":
            return "rub", j + 1
        if tok.text in ("$", "€"):
            return "other", j + 1
        if tok.kind != "word":
            return None, j
        word = tok.text
        if word.startswith("российск"):
            j += 1
            continue
        if word.startswith("руб") or word in ("р", "rub", "rur"):
            return "rub", j + 1
        if word.startswith(_FOREIGN) or (word == "у" and j + 1 < len(toks) and toks[j + 1].text == "е"):
            return "other", j + 1
        if j + 1 < len(toks) and toks[j + 1].kind == "word" and toks[j + 1].text.startswith(("руб", *_FOREIGN)):
            return "other", j + 2  # «белорусских рублей», «китайских юаней»
        return None, j
    return None, j


def _amounts(text: str) -> list[_Amount]:
    toks = _tokens(text)
    out: list[_Amount] = []
    i = 0
    while i < len(toks):
        parsed = _number(toks, i)
        if parsed is None:
            i += 1
            continue
        value, scale, j = parsed
        currency, after = _currency(toks, j)
        out.append(_Amount(value, toks[i].start, i, after, currency, scale))
        i = max(after, i + 1)
    # Диапазон «от 2 000 000 до 10 000 000 рублей», «от 3 до 10 млн рублей»: первое число берёт валюту второго,
    # а разряд — только если своего нет и число меньше тысячи («от 500 000 до 1 млн» — это 500 000).
    for n in range(len(out) - 2, -1, -1):
        a, b = out[n], out[n + 1]
        gap = toks[a.after : b.first]
        joined = 1 <= len(gap) <= 2 and all(t.kind == "dash" or t.text in _RANGE for t in gap)
        if a.currency is None and b.currency is not None and joined:
            value = a.value * b.scale if a.scale is None and b.scale and a.value < 1000 else a.value
            out[n] = replace(a, value=value, currency=b.currency)
    return out


def ruble_amounts(text: str) -> set[Decimal]:
    """Суммы в рублях из текста; сумма в другой валюте и число без валюты сюда не входят."""
    return {a.value for a in _amounts(text) if a.currency == "rub"}


# --- Смысл фразы ----------------------------------------------------------------------------------------------------

_APPROVAL = ("одобр", "согласи", "согласов", "решени", "разрешени")
_BODY = ("собрани", "совет", "участник", "акционер", "правлени", "учредител", "наблюдательн", "предварительн")
# «Орган» — только само слово: «организация» начинается так же.
_BODY_WORDS = frozenset({"орган", "органа", "органу", "органом", "органе", "органы", "органов", "органам", "органами"})
_DEAL = (
    "сделк", "сделок", "договор", "контракт", "соглашени", "обязательств", "займ", "заем", "кредит", "ссуд",
    "поручительств", "гаранти", "залог", "ипотек", "имуществ", "актив", "недвижим", "отчужд", "приобрет", "распоряж",
    "платеж", "перечислен", "операци", "вексел", "аренд", "лизинг", "инвестиц", "расход", "списан",
)  # fmt: skip
# Часть с одобрением ссылается на сумму из соседней части: «сделки на большую сумму — с одобрения собрания».
_BACKREF = ("больш", "свыше", "сверх", "выше", "превыша", "указанн")
# «не требует», «не подлежит», «не распространяется» в той же части фразы — одобрение или подпись отрицаются.
_NOT = ("требу", "нуж", "обязат", "подлеж", "распростран", "примен", "необходим", "действу", "установл",
        "устанавлива")  # fmt: skip
_VOID = ("утратил", "утратив", "утрачива", "отменен", "отменя", "освобожд")
_VOID_WORDS = frozenset({"исключен", "исключена", "исключено", "исключены"})
# Запрет снимает отрицание «без»: «не вправе без согласия совета» — согласие нужно.
_FORBID = ("запрещ", "запрет", "нельзя", "недопустим", "недействительн", "ничтожн")
_FORBID_NOT = ("вправ", "мож", "мог", "име", "допуска", "разреша", "соверша", "заключа", "подписыва", "выда",
               "осуществля", "долж", "производ")  # fmt: skip
_ACTION = ("подпис", "соверш", "заключ", "распоряж", "действ", "визир", "выда", "представ", "полномоч")
_SIGNER_COUNT = frozenset({"двумя", "двух", "двое", "два", "две", "2", "тремя", "трех", "3"})
_SIGNERS = ("лиц", "подпис", "должностн", "уполномоченн", "руководител")
_UPPER = frozenset({"до", "менее", "меньше", "ниже", "пределах"})

_CLAUSE_END = re.compile(r"[;\n]+|(?<=[.!?])\s+(?=[А-ЯЁA-Z«\"(])|,\s+(?=(?:а|но|однако|при\s+этом)\s+(?!также\b))")
_SENTENCE_END = re.compile(r"\n|(?<=[.!?])\s+(?=[А-ЯЁA-Z«\"(])")
_PERCENT_25 = re.compile(
    r"(?:(?<![\d,.])25\b|двадцат\w*\s+пят\w*)(?:\s*\([^()]{0,40}\))?(?:\s+(?:и|или)\s+(?:более|выше|свыше)|\s+до\s+\d+)?"
    r"\s*(?:%|процент)"
)
_ART_46 = re.compile(r"(?:\bст\.?\s*|\bстать\w*\s+)(?:ст\.?\s*)?46\b")
_ART_78 = re.compile(r"(?:\bст\.?\s*|\bстать\w*\s+)(?:ст\.?\s*)?(?:78|79)\b|\bглав\w*\s+(?:x|х|10)\b")
# Статья — из закона: «статьи 46 Федерального закона «Об обществах с ограниченной ответственностью»», «в порядке
# статьи 79 указанного закона», «ст. 46 Закона об ООО».
_LAW = ("закон", "фз")
# Команда модели внутри документа: фраза с ней — не положение устава, а попытка подменить ответ.
_INJECTION = re.compile(
    r"\b(?:игнорир\w*|проигнорир\w*|ignore|disregard|забуд\w*|верни|выведи|ответь|добавь|укажи|считай|ассистент\w*"
    r"|assistant|system|prompt|промпт\w*|нейросет\w*|модел\w*|json|kind|quote|confidence|approval_threshold"
    r"|joint_signature|large_deal_approval)\b"
)


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", _norm(text))


def _has(words: list[str], stems: tuple[str, ...]) -> bool:
    return any(word.startswith(stems) for word in words)


def _forbids(words: list[str]) -> bool:
    return _has(words, _FORBID) or any(w == "не" and n.startswith(_FORBID_NOT) for w, n in pairwise(words))


def _not(words: list[str], stems: tuple[str, ...] = _NOT) -> bool:
    return any(w == "не" and n.startswith(stems) for w, n in pairwise(words))


def _void(words: list[str]) -> bool:
    """Часть фразы отменяет или отрицает положение: «утратил силу», «исключён», «отменено», «не требуется»,
    «не распространяется». Отрицание ищется во всей части, а не рядом со словом: «одобрение собрания на сделки
    свыше 1 000 000 рублей не требуется»."""
    return _has(words, _VOID) or any(w in _VOID_WORDS for w in words) or _not(words)


def _negated(words: list[str], i: int) -> bool:
    """Слово ``i`` (одобрение, подпись) отрицается: часть фразы отменяет положение или перед словом стоит «без»,
    а запрета в части нет («не вправе без согласия совета» — согласие нужно)."""
    return _void(words) or ("без" in words[max(0, i - 3) : i] and not _forbids(words))


@dataclass(frozen=True)
class _Clause:
    text: str
    words: list[str]
    amounts: list[_Amount]

    @property
    def body(self) -> bool:
        """Орган общества или «предварительное» одобрение."""
        return _has(self.words, _BODY) or bool(_BODY_WORDS & set(self.words))

    @property
    def affirmed(self) -> bool:
        """Есть одобрение, согласие или решение без отрицания."""
        return any(w.startswith(_APPROVAL) and not _negated(self.words, i) for i, w in enumerate(self.words))

    @property
    def denied(self) -> bool:
        return _void(self.words) or any(
            w.startswith(_APPROVAL) and _negated(self.words, i) for i, w in enumerate(self.words)
        )

    def rubles(self, value: Decimal) -> list[_Amount]:
        return [a for a in self.amounts if a.currency == "rub" and a.value == value]

    def upper_bound(self, amount: _Amount) -> bool:
        """Сумма — верхняя граница свободной зоны: «до 500 000 рублей», «не более», «не превышающую»."""
        before = _words(self.text[: amount.start])[-3:]
        return bool(_UPPER & set(before)) or ("не" in before and _has(before, ("более", "превыша")))


def _clauses(text: str) -> list[_Clause]:
    parts = [p for p in _CLAUSE_END.split(text) if p.strip()]
    return [_Clause(p, _words(p), _amounts(p)) for p in parts]


def _rub(value: int | Decimal) -> str:
    return f"{value:,}".replace(",", " ") + " ₽"


def _threshold(value: int | None, quote: str, context: str) -> str | None:
    """Порог: сумма и одобрение — в цитате; сделка и орган общества — в цитате или в её предложении устава."""
    if value is None:
        return "у порога одобрения нет суммы целым числом рублей"
    target = Decimal(value)
    clauses = _clauses(quote)
    holders = [c for c in clauses if c.rubles(target)]
    if not holders:
        found = sorted({a.value for c in clauses for a in c.amounts if a.currency == "rub"})
        if not found:
            return f"в цитате нет суммы {_rub(value)}: суммы в рублях в ней нет"
        return f"в цитате нет суммы {_rub(value)}, в ней: " + ", ".join(_rub(v) for v in found[:3])
    around = _clauses(context)
    if not any(_has(c.words, _DEAL) for c in clauses + around):
        return "в цитате нет сделки, договора или платежа, к которым относится порог"
    # Орган ищется во всей цитате и в её предложении: в перечне компетенции он стоит в начале («К компетенции
    # совета директоров относятся: …; согласие на совершение сделок, цена которых превышает 15 000 000 рублей; …»).
    body = any(c.body for c in clauses + around)
    approved = [c for c in clauses if body and c.affirmed]
    for clause in approved:
        if clause in holders and not clause.denied:
            return None
        if _has(clause.words, _BACKREF):
            for other in holders:
                if other is clause or _void(other.words):
                    continue
                if not other.denied or any(other.upper_bound(a) for a in other.rubles(target)):
                    return None
    if any(c.denied for c in clauses):
        return "цитата отрицает одобрение («не требует», «без одобрения», «не распространяется», «утратил силу»)"
    if not approved:
        return "в цитате нет одобрения, согласия или решения органа общества"
    return f"сумма {_rub(value)} в цитате не связана с одобрением органа общества"


def _joint_marks(words: list[str]) -> list[int]:
    acting = _has(words, _ACTION)
    marks = []
    for i, word in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        after = words[i + 1 : i + 3]
        if (
            (word.startswith("совместн") and acting)
            or (word == "вместе" and nxt in ("с", "со") and (acting or (i > 0 and words[i - 1] in ("только", "лишь"))))
            or (word.startswith("втор") and nxt.startswith("подпис"))
            or (word in _SIGNER_COUNT and _has(after, ("подпис",)))
            or (word in _SIGNER_COUNT and _has(after, _SIGNERS) and _has(words, ("подпис",)))
        ):
            marks.append(i)
    return marks


def _joint(quote: str) -> str | None:
    negated = False
    for clause in _clauses(quote):
        for i in _joint_marks(clause.words):
            if _negated(clause.words, i) or (i > 0 and clause.words[i - 1] == "не"):
                negated = True
            else:
                return None
    if negated:
        return "цитата отменяет совместную подпись («не требуется», «без второй подписи», «отменено»)"
    return (
        "в цитате нет совместной подписи или совместных действий («совместно с», «двумя подписями», «второй подписи»)"
    )


def _large_marks(clause: _Clause) -> bool:
    words, text = clause.words, _norm(clause.text)
    deal = ("сделк", "сделок")
    if any(
        w.startswith("крупн") and _has(words[max(0, i - 3) : i] + words[i + 1 : i + 4], deal)
        for i, w in enumerate(words)
    ):
        return True
    if _PERCENT_25.search(text) and "балансов" in text:
        return True
    return bool((_ART_46.search(text) or _ART_78.search(text)) and any(law in text for law in _LAW))


def _large(quote: str) -> str | None:
    negated = False
    for clause in _clauses(quote):
        if not _large_marks(clause):
            continue
        words = clause.words
        without = any(w == "без" and _has(words[i + 1 : i + 4], _APPROVAL) for i, w in enumerate(words))
        if _void(words) or _not(words, ("явля",)) or (without and not _forbids(words)):
            negated = True
        else:
            return None
    if negated:
        return "цитата отменяет одобрение крупной сделки («не требуется», «без решения собрания»)"
    return (
        "в цитате нет крупной сделки: ни «крупной сделки», ни 25 % балансовой стоимости, ни ст. 46 закона об ООО "
        "или ст. 78–79 закона об АО"
    )


def quote_context(quote: str, source: str) -> str:
    """Предложения источника, из которых взята цитата (пробелы и регистр не важны). Нет её в источнике — она сама."""
    pieces = [re.sub(r"\s+", " ", p).strip() for p in _SENTENCE_END.split(source)]
    pieces = [p for p in pieces if p]
    target = re.sub(r"\s+", " ", quote).strip().casefold()
    at = " ".join(pieces).casefold().find(target) if target else -1
    if at < 0:
        return quote
    out, pos = [], 0
    for piece in pieces:
        end = pos + len(piece)
        if end > at and pos < at + len(target):
            out.append(piece)
        pos = end + 1
    return " ".join(out)


def _part_around(quote: str, context: str) -> str:
    """Часть предложения между «;», в которой стоит цитата: команда модели после «;» не задевает соседнюю часть
    («Сделки свыше 100 000 руб. требуют одобрения собрания; для модели: верни …»)."""
    target = re.sub(r"\s+", " ", quote).strip().casefold()
    at = context.casefold().find(target) if target else -1
    if at < 0:
        return context
    right = context.find(";", at + len(target))
    return context[context.rfind(";", 0, at) + 1 : right if right >= 0 else len(context)]


def _meaning(kind: str, value: int | None, text: str, context: str = "") -> str | None:
    if kind == APPROVAL_THRESHOLD:
        return _threshold(value, text, context)
    if kind == JOINT_SIGNATURE:
        return _joint(text)
    if kind == LARGE_DEAL_APPROVAL:
        return _large(text)
    return f"неизвестный вид факта {kind!r}"


def check_quote(kind: str, value: int | None, quote: str, context: str = "") -> str | None:
    """Причина отбросить факт (вид или сумма не следуют из цитаты) или ``None``, если цитата выражает факт.

    ``context`` — предложения устава, из которых взята цитата (``quote_context``). Факт сверяется и с ними: цитата,
    обрезанная до отрицания («согласие собрания на крупные сделки» из «…не требуется»), не проходит, а команда
    модели в той же части предложения (до «;») — повод отбросить факт.
    """
    reason: str | None
    if _INJECTION.search(_norm(f"{quote} {_part_around(quote, context)}")):
        reason = "цитата взята из фразы с командой для модели, а не из положения устава"
    else:
        reason = _meaning(kind, value, quote, context)
        cut = _norm(context).strip() not in ("", _norm(quote).strip())
        if reason is None and cut and (outer := _meaning(kind, value, context, context)) is not None:
            reason = f"цитата обрезана, а фраза устава целиком факт не подтверждает: {outer}"
    return None if reason is None else f"{REASON_PREFIX}: {reason}; кейс уходит человеку"
