// Колода для заявки в программу Точки для стартапов. Сборка (make deck-tochka):
//   DECK_PROFILE=tochka node build_deck.js ../../evidence.json ../slides/Mandat_Tochka.pptx
// Макеты, помощники, графика и все числа — те же, что у основной колоды: build_deck.js передаёт их сюда, поэтому
// две колоды не расходятся ни в стиле, ни в цифрах. Порядок слайдов — шаблон инвестиционной презентации Точки:
// Summary, Pitch, рынок, клиенты, проблема, решение, технология, конкуренты, преимущества, почему сейчас, трекшн,
// бизнес-модель, каналы и GTM, финансы, дорожная карта, команда, инвестиции; в приложении — неудобные вопросы.
// У крупных чисел — метка, на чём число держится: факт, замер, расчёт модели, допущение, гипотеза или план.
"use strict";
const fs = require("fs");
const path = require("path");

module.exports = async function tochkaDeck(ctx) {
  const {
    pres, G, ANNA, POSE, ROOT, ASSETS, C, HEX, TINT, FONT, SERIF, L, W, R, TOP, BOTTOM, GAP,
    T, card, tile, pill, pillTextW, arrow, vline, bullets, band, slide, table, pages, typo, typoRuns, squarePhoto,
    N, RULES, TESTS, DEMOS, COVER, READY, FUZZ_TXT, CBR, AVG_Q3, MODEL, BANK, SENS, PAYBACK, UNIT, SHOW, SCRUB,
    EFFECT_RAW, plural, comma, pct, ruNum,
  } = ctx;

  pres.title = "Мандат — инвестиционная презентация для программы Точки для стартапов";
  pres.subject = "Проверка полномочий представителя компании для банков";

  // ---------- Числа: базовый сценарий финансовой модели ----------
  const S = MODEL.calc[1].series, K = MODEL.calc[1].const, MK = MODEL.market, U = MODEL.unit;
  const YEARS = MODEL.years, Y0 = YEARS[0], YN = YEARS[YEARS.length - 1];
  const one = (x) => comma(Math.abs(x) < 0.05 ? 0 : x, 1);
  // Месяцы окупаемости — как в основной колоде и пакете аналитики: до года с десятыми.
  const months = (m) => {
    const v = m >= 12 ? Math.round(m) : Math.round(m * 10) / 10;
    return Number.isInteger(v) ? `${v} ${plural(v, "месяц", "месяца", "месяцев")}` : `${comma(v, 1)} месяца`;
  };
  const signed = (x, d = 1) => (Math.abs(x) < 0.5 * 10 ** -d ? comma(0, d) : comma(x, d).replace("-", "−"));
  const r0 = (x) => String(Math.round(x));
  const banks = (n) => `${n} ${plural(n, "банк", "банка", "банков")}`;

  // Транши — из денежного потока базового сценария: первый покрывает два первых года, второй — остаток потребности.
  // Потребность модели — самый глубокий накопленный денежный поток с запасом (лист «Допущения», buffer).
  const FUND = K.funding, BUFFER = K.buffer;
  const TR1 = -S.cum[1] * (1 + BUFFER), TR2 = FUND - TR1;
  if (!(TR1 > 0 && TR2 > 0) || Math.abs(-K.min_cum * (1 + BUFFER) - FUND) > 0.05) {
    throw new Error(`транши не сходятся с потребностью модели: ${TR1}, ${TR2}, ${FUND}`);
  }
  // На что пойдут деньги первого транша: расходы двух первых лет по статьям модели; сумма статей — opex.
  const two = (key) => S[key][0] + S[key][1];
  const USE = [
    ["Команда: оклады и взносы", two("payroll") + two("contrib")],
    ["Информационная безопасность", two("cost_sec")],
    ["Продажи и пилоты", two("cost_sales")],
    ["Юристы, серверы, оборудование", two("cost_legal") + two("cost_infra") + two("cost_hw") + two("cost_start")],
    ["Администрирование", two("cost_admin")],
    ["Резерв на непредвиденное", two("cost_res")],
  ];
  const OPEX2 = two("opex"), REV2 = two("revenue");
  if (Math.abs(USE.reduce((a, [, v]) => a + v, 0) - OPEX2) > 0.05) throw new Error("статьи расходов 2027–2028 не сходятся с opex модели");
  // Условие безубыточности — из листа «Чувствительность»: сколько ещё банков уровня 1 нужно к последнему году.
  const UP = SENS && SENS.vendor.find((r) => r.npv_tv >= 0);
  if (!UP) throw new Error("нет sensitivity.json или в нём нет варианта с неотрицательным NPV: пересоберите build_model.py");
  // Тот же вариант модель считает на листе «Пять банков уровня 1»: слайды 15 и 20 ссылаются на него, числа должны совпасть.
  const FIVE = MODEL.five_t1 && MODEL.five_t1.const;
  if (!FIVE || UP.banks_t1_other !== 4 || Math.abs(FIVE.npv_tv - UP.npv_tv) > 1e-6 || Math.abs(FIVE.funding - UP.funding) > 1e-6) {
    throw new Error("лист «Пять банков уровня 1» расходится с sensitivity.json: пересоберите build_model.py и sensitivity.py");
  }

  // Найм по годам — из плана модели (лист «План»): кого добавляем в штат в каждом году базового сценария.
  const ROLE = { dev: "разработчик", lawyer: "юрист-аналитик правил", impl: "инженер внедрения", qa: "инженер качества и ИБ", sales: "менеджер по работе с банками" };
  const HIRES = YEARS.map((y, i) => {
    const who = [];
    for (const role of MODEL.plan.roles) {
      if (role.id === "founders") continue;
      const now = role.values[1][i], before = i ? role.values[1][i - 1] : role.start;
      if (now > before) who.push(now - before === 1 ? ROLE[role.id] : `${ROLE[role.id]} ×${comma(now - before, 1)}`);
    }
    return [String(y), who.join(", ") || "—", String(S.hc[i])];
  });
  const salesYear = YEARS[MODEL.plan.roles.find((r) => r.id === "sales").values[1].findIndex((v) => v > 0)];

  // Даты релизов — из CHANGELOG.md.
  const CHANGELOG = fs.readFileSync(path.join(ROOT, "CHANGELOG.md"), "utf8");
  const released = (v) => (CHANGELOG.match(new RegExp(`^## ${v.replace(/\./g, "\\.")} — (\\d{2}\\.\\d{2}\\.\\d{4})`, "m")) || [])[1];
  const FIRST = released("0.1.0"), LAST = released(N.version);
  if (!FIRST || !LAST) throw new Error(`CHANGELOG.md: нет даты релиза 0.1.0 или ${N.version}`);
  const MONTH = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"];
  const [, fm, fy] = FIRST.split(".").map(Number);
  const STARTED = `${MONTH[fm - 1][0].toUpperCase()}${MONTH[fm - 1].slice(1)} ${fy}`;
  const LOSS_K = Math.round(CBR.q3.avgMln * 100) * 10; // «около 750 тысяч» — до десятков тысяч рублей
  if (new Set(SCRUB.segments.map((x) => x.verdict)).size !== 4) throw new Error("в ответах по датам кейса 14 не четыре вида вердикта");

  // ---------- Помощники этой колоды ----------
  // Метка у числа: на чём оно держится. Цвета — как у вердиктов: зелёный — проверено, синий — расчёт, жёлтый — допущение.
  const KIND = {
    fact: ["факт", "E2F4EB", "0B6B44"],
    measure: ["замер", "E2F4EB", "0B6B44"],
    calc: ["расчёт модели", TINT.blue, HEX.accent1],
    assume: ["допущение", "FFF1D4", "7A4E00"],
    hypo: ["гипотеза", "E8ECF3", "3B4864"],
    plan: ["план модели", "E8ECF3", "3B4864"],
  };
  function chip(s, x, y, kind, o = {}) {
    const [base, fill, color] = Array.isArray(kind) ? kind : KIND[kind];
    const label = o.label ?? base, size = o.size ?? 9, h = o.h ?? 0.24;
    const w = pillTextW(label, size) * 1.1 + 0.26;
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x, y, w, h, rectRadius: h / 2, fill: { color: fill }, line: { type: "none" }, objectName: `Метка: ${label}` });
    T(s, label, x + 0.1, y, w - 0.2, h, { size, bold: true, color, align: "center", valign: "middle" });
    return w;
  }
  // Таблица с числами: шапка тёмно-синяя, числа по правому краю, строки с чередованием.
  function numTable(s, header, rows, x, y, w, colW, o = {}) {
    const size = o.size ?? 12;
    const alignAt = (i) => (o.align ? o.align[i] : i ? "right" : "left");
    const head = header.map((t, i) => ({
      text: typo(t), options: { bold: true, color: "FFFFFF", fill: { color: HEX.dk2 }, fontSize: size, valign: "middle", align: alignAt(i), fontFace: FONT },
    }));
    const body = rows.map((r, ri) => r.map((t, i) => ({
      text: typo(t),
      options: {
        fontSize: size, valign: "middle", align: alignAt(i), fontFace: FONT, bold: i === 0 || ri === o.bold,
        color: i === 0 ? HEX.dk2 : ri === o.bold ? HEX.accent1 : HEX.dk1, fill: { color: ri === o.bold ? TINT.blue : ri % 2 ? TINT.soft : "FFFFFF" },
      },
    })));
    s.addTable([head, ...body], {
      x, y, w, colW, border: { type: "solid", pt: 0.75, color: TINT.line }, margin: [3, 8, 3, 8],
      rowH: [o.headH ?? 0.42, ...rows.map(() => o.rowH ?? 0.4)], autoPage: false, objectName: o.name ?? "Таблица",
    });
  }
  const darkCard = (s, x, y, w, h) => card(s, x, y, w, h, { fill: C.text2, line: null });
  const divider = (s, x, y, w, color = TINT.line) => s.addShape(pres.shapes.LINE, { x, y, w, h: 0, line: { color, width: 0.75 }, objectName: "Разделитель" });

  // =====================================================================
  pres.addSection({ title: "Питч" });

  // ---------- 1. Обложка ----------
  {
    const s = pres.addSlide({ masterName: "Обложка", sectionTitle: "Питч" });
    s.addImage({ data: ANNA.cover.data, x: ANNA.cover.x, y: 0, w: ANNA.cover.w, h: ANNA.cover.h, altText: "Анна, амбассадор «Мандата», в полный рост приветствует поднятой ладонью", objectName: "Фото амбассадора" });
    T(s, "Заявка в программу Точки для стартапов", L, 0.55, 7.0, 0.55, { size: 12, color: TINT.ice });
    s.addImage({ data: G.lockupDark, x: L, y: 1.6, w: 3.9, h: 0.78, altText: "Логотип «Мандата»", objectName: "Логотип" });
    s.addText(typoRuns([{ text: "Единое окно полномочий", options: { breakLine: true } }, { text: "для бизнес-клиентов банка", options: { fontFace: SERIF, italic: true, bold: false, fontSize: 30, color: "8FD0FF" } }]), { placeholder: "title" });
    T(s, "Отвечает, может ли человек провести операцию от имени компании в этот день, и показывает, на чём держится ответ: поле документа, запись реестра, статья закона", L, 3.8, 6.3, 1.0, { size: 15, color: TINT.ice, lsm: 1.1 });
    let px = L;
    for (const k of ["ok", "no", "rv", "nd"]) px += pill(s, px, 5.0, k, { size: 9.5, h: 0.34 }) + 0.12;
    T(s, "Коньков Дмитрий", L, 6.12, 4.0, 0.34, { size: 14, bold: true, color: C.background1 });
    T(s, "руководитель проекта «Мандат»", L, 6.46, 4.0, 0.3, { size: 12, color: TINT.ice });
    T(s, "Инвестиционная презентация · декабрь 2026", 4.0, 6.46, 4.2, 0.3, { size: 12, color: TINT.ice, align: "right" });
    T(s, "Анна — фирменный персонаж «Мандата», не член команды", R - 4.2, 7.08, 4.2, 0.26, { size: 9, color: TINT.ice, align: "right", valign: "middle" });
    s.addNotes("[0:00–0:10] Здравствуйте, я Дмитрий Коньков, проект «Мандат». Мы отвечаем банку, может ли человек провести операцию за компанию в этот день, и показываем почему.");
  }

  // ---------- 2. Summary ----------
  {
    const s = slide("Контент", "Питч", "SUMMARY", "MVP проверки полномочий готов; ищем у Точки пилот на одной операции и инвестиции двумя траншами",
      `Финансовая модель ${MODEL.version} из пакета аналитики, базовый сценарий; даты релизов — CHANGELOG.md; числа о продукте — прогон ${N.asOf}`);
    const LW = 7.75, cw = (LW - GAP) / 2, rg = 0.2, ch = (BOTTOM - TOP - 2 * rg) / 3;
    const facts = [
      ["КАТЕГОРИЯ И МОДЕЛЬ", "Регтех для банков, B2B", "Подписка и плата за внедрение; платит банк, который обслуживает компании"],
      ["ГЕОГРАФИЯ", "Россия", "Российские МЧД, ЕГРЮЛ и уставы; ядро ставится в контур банка"],
      ["СТАДИЯ", `MVP, релиз ${N.version} подписан`, "Выручки нет: 2025 и 2026 годы — 0 ₽. Протокол пилота готов к согласованию"],
      ["ИНВЕСТИЦИИ ДО СЕГОДНЯ", "Внешних инвестиций нет", "MVP построен силами двух основателей"],
      ["КОМАНДА", "Два основателя", "Продукт и архитектура — Дмитрий Коньков, аналитика и качество — Елена Конькова"],
      ["ДАТА СТАРТА", STARTED, `Первая версия — ${FIRST}, подписанный релиз ${N.version} — ${LAST}`],
    ];
    facts.forEach(([k, v, t], i) => {
      const x = L + (i % 2) * (cw + GAP), y = TOP + Math.floor(i / 2) * (ch + rg);
      card(s, x, y, cw, ch);
      T(s, k, x + 0.25, y + 0.18, cw - 0.5, 0.26, { size: 10.5, bold: true, color: C.accent1, cs: 1.2, valign: "middle" });
      T(s, v, x + 0.25, y + 0.46, cw - 0.5, 0.38, { size: 15, bold: true, color: C.text2, valign: "middle" });
      T(s, t, x + 0.25, y + 0.86, cw - 0.5, ch - 0.94, { size: 11.5, color: C.text1 });
    });
    const x2 = L + LW + GAP, w2 = R - x2, h2 = BOTTOM - TOP;
    darkCard(s, x2, TOP, w2, h2);
    T(s, "ЗАПРОС К ТОЧКЕ", x2 + 0.3, TOP + 0.25, w2 - 0.6, 0.28, { size: 10.5, bold: true, color: HEX.accent2, cs: 1.2, valign: "middle" });
    T(s, `${one(FUND)} млн ₽`, x2 + 0.3, TOP + 0.6, w2 - 0.6, 0.62, { size: 32, bold: true, color: C.background1, valign: "middle" });
    T(s, `инвестиций на ${Y0}–${YN} годы по базовому сценарию модели, с запасом ${Math.round(BUFFER * 100)}%`, x2 + 0.3, TOP + 1.25, w2 - 0.6, 0.55, { size: 11.5, color: TINT.ice });
    [
      [`Транш 1 · ${one(TR1)} млн ₽`, `${Y0}–${YEARS[1]}: пилот, первый договор, команда до ${S.hc[1]} человек`],
      [`Транш 2 · ${one(TR2)} млн ₽`, `${YEARS[2]}–${YN}: рост до ${banks(S.banks[4])} с договором`],
    ].forEach(([v, t], i) => {
      const y = TOP + 1.95 + i * 0.86;
      divider(s, x2 + 0.3, y, w2 - 0.6, "2E4F9E");
      T(s, v, x2 + 0.3, y + 0.1, w2 - 0.6, 0.32, { size: 14, bold: true, color: HEX.accent2, valign: "middle" });
      T(s, t, x2 + 0.3, y + 0.42, w2 - 0.6, 0.42, { size: 11.5, color: TINT.ice });
    });
    const yb = TOP + 1.95 + 2 * 0.86 + 0.12, hb = BOTTOM - 0.2 - yb;
    card(s, x2 + 0.2, yb, w2 - 0.4, hb, { fill: TINT.navyTile, line: null, shadow: false, name: "Плашка пилота" });
    T(s, "И пилот: 6 недель теневого режима на одной операции — праве представителя по МЧД подписывать платежи в интернет-банке", x2 + 0.4, yb, w2 - 0.8, hb, { size: 13, bold: true, color: C.background1, valign: "middle" });
    s.addNotes(`[0:10–0:35] Коротко о проекте. «Мандат» — регтех для банков, которые обслуживают компании: подписка и плата за внедрение. MVP готов, релиз подписан, выручки пока нет. Нас двое, начали в октябре. У Точки просим пилот на одной операции и около ${r0(FUND)} миллионов инвестиций двумя траншами под пройденные этапы.`);
  }

  // ---------- 3. Pitch ----------
  {
    const s = slide("Контент", "Питч", "PITCH", "Банку, где сотрудник вручную сверяет МЧД, ЕГРЮЛ и устав, «Мандат» даёт один ответ с доказательством",
      `Цена проверки — базовый сценарий финансовой модели; качество — прогон ${N.asOf} на корпусе из ${N.cases} кейсов; демо — konkovdv.github.io/Mandat`);
    const rows = [
      ["ДЛЯ КОГО", "Для банков, которые обслуживают компании и принимают от их представителей машиночитаемые доверенности (МЧД)"],
      ["НЕ ДОВОЛЬНЫ", "Право подписи сверяют вручную по МЧД, выписке ЕГРЮЛ и уставу, а смену директора между обращениями клиента сверка «на сегодня» не замечает"],
      ["НАШ ПРОДУКТ", `«Мандат» — проверка полномочий представителя на дату операции: ${RULES}, четыре вердикта, журнал и удостоверение`],
      ["ПОЗВОЛЯЕТ", `Отвечать сразу по однозначным пакетам и отдавать спорные человеку с досье. Проверка обходится ≈${UNIT.mandat} ₽ против ≈${UNIT.manual} ₽ вручную`],
      ["В ОТЛИЧИЕ ОТ", "Реестра МЧД, ЭДО и сервисов данных, которые отвечают про документ или компанию, а не про право на эту операцию в этот день"],
      ["МЫ СДЕЛАЛИ", `MVP с подписанным релизом: ${TESTS}, ${N.falseConfirmed} ложных «да» на ${N.negatives} ловушках, допуск платежа по OpenID AuthZEN, демо в браузере`],
    ];
    const rg = 0.1, rh = (BOTTOM - TOP - 5 * rg) / 6, lw = 2.25;
    rows.forEach(([k, t], i) => {
      const y = TOP + i * (rh + rg), dark = i === 5, hl = i === 3;
      card(s, L, y, W, rh, dark ? { fill: C.text2, line: null } : hl ? { fill: TINT.blue, line: TINT.blueLine, shadow: false } : {});
      T(s, k, L + 0.3, y, lw - 0.3, rh, { size: 11, bold: true, color: dark ? HEX.accent2 : C.accent1, cs: 1.2, valign: "middle" });
      T(s, t, L + lw, y, W - lw - 0.3, rh, { size: 14, color: dark ? C.background1 : C.text1, valign: "middle", bold: dark });
    });
    s.addNotes(`[0:35–0:55] Питч одной фразой. Банку, где сотрудник вручную сверяет доверенность, выписку и устав, «Мандат» даёт один ответ с нормой и полем документа. В отличие от реестра и сервисов данных, он отвечает про право на эту операцию сегодня. И проверка выходит в ${UNIT.ratio} раза дешевле ручной.`);
  }

  // ---------- 4. Рынок ----------
  {
    const tam = MK.tam[1], sam = MK.sam[1], som = MK.som[1];
    const s = slide("Контент", "Питч", "РЫНОК", `Рынок — ${banks(MK.banks_total[1])}: TAM ${r0(tam)} млн ₽ в год, SAM ${r0(sam)} млн ₽, к ${YN} году берём ${r0(som)} млн ₽`,
      "Финансовая модель, лист «Рынок»: базовый сценарий, цены 2027 года; методика и источники — «Рынок» в пакете аналитики (Mandat_03_market.pdf); МСП — реестр МСП на 10.07.2026; KYB — Mordor Intelligence");
    const LW = 7.45, rg = 0.18, rh = (BOTTOM - TOP - 2 * rg) / 3;
    const rows = [
      [tam, "TAM — все банки России, одна операция", `${banks(MK.banks_total[1])} в ценах ${Y0} года; при всех операциях банка — ${r0(MK.tam_full[1])} млн ₽ в год`, "calc"],
      [sam, "SAM — банки уровней 1 и 2", `${MK.banks_t1[1]} системно значимых и ${MK.banks_t2[1]} крупных и средних банков с корпоративным ДБО; при всех операциях — ${r0(MK.sam_full[1])} млн ₽`, "calc"],
      [som, `SOM к ${YN} году — ${banks(S.banks[4])} с договором`, `годовая подписка в ценах ${Y0} года, в ценах ${YN}-го — ${r0(MK.som_nominal[1])} млн ₽; ${pct(MK.som_share[1], 0)} SAM при всех операциях; план продаж — слайд 14`, "plan"],
    ];
    rows.forEach(([v, head, text, kind], i) => {
      const y = TOP + i * (rh + rg);
      card(s, L, y, LW, rh);
      T(s, `${r0(v)} млн ₽`, L + 0.25, y + 0.16, 2.3, 0.56, { size: 26, bold: true, color: C.accent1, valign: "middle" });
      chip(s, L + 0.27, y + 0.8, kind);
      T(s, head, L + 2.65, y + 0.18, LW - 2.9, 0.32, { size: 13.5, bold: true, color: C.text2, valign: "middle" });
      T(s, text, L + 2.65, y + 0.52, LW - 2.9, 0.58, { size: 11, color: C.text1 });
      const bx = L + 0.25, bw = LW - 0.5, by = y + rh - 0.34;
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: bx, y: by, w: bw, h: 0.14, rectRadius: 0.07, fill: { color: TINT.soft }, line: { type: "none" }, objectName: "Шкала" });
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: bx, y: by, w: Math.max(0.14, (bw * v) / tam), h: 0.14, rectRadius: 0.07, fill: { color: i === 2 ? HEX.accent2 : HEX.accent1 }, line: { type: "none" }, objectName: `Доля от TAM: ${head}` });
    });
    const x2 = L + LW + GAP, w2 = R - x2, h1 = 2.05;
    card(s, x2, TOP, w2, h1, { fill: TINT.blue, line: TINT.blueLine, shadow: false });
    T(s, "Сверка сверху вниз", x2 + 0.25, TOP + 0.18, w2 - 0.5, 0.3, { size: 13, bold: true, color: C.text2, valign: "middle" });
    T(s, `${r0(MK.pool_bank[1])} млн ₽ в год`, x2 + 0.25, TOP + 0.52, w2 - 0.5, 0.5, { size: 22, bold: true, color: C.accent1, valign: "middle" });
    T(s, `ценность задачи для банков: время сотрудников и предотвращённые потери. TAM снизу вверх — ${pct(MK.tam_vs_pool[1], 0)} от неё`, x2 + 0.25, TOP + 1.06, w2 - 0.5, 0.85, { size: 11, color: C.text1 });
    const y2 = TOP + h1 + GAP, h2 = BOTTOM - y2;
    card(s, x2, y2, w2, h2);
    T(s, "Рост за пределами SOM", x2 + 0.25, y2 + 0.18, w2 - 0.5, 0.3, { size: 13, bold: true, color: C.text2, valign: "middle" });
    bullets(s, [
      "6,6 млн субъектов МСП — сервис «Мои полномочия» для клиентов банка",
      "некредитные финансовые организации — с 2029 года",
      "мандаты ИИ-агентов бизнес-клиентов — 2027–2028 годы",
      "для ориентира — мировой рынок проверки компаний (KYB): 6,1 → 15,2 млрд долл. к 2031 году",
    ], x2 + 0.25, y2 + 0.6, w2 - 0.5, h2 - 0.7, { size: 11.5, psa: 6 });
    s.addNotes(`[0:55–1:15] Рынок. TAM — ${r0(tam)} миллионов рублей в год: все банки страны на одной операции. SAM — ${r0(sam)} миллионов, это ${MK.banks_t1[1] + MK.banks_t2[1]} крупнейших банков. К ${YN} году берём ${r0(som)} миллионов, это ${banks(S.banks[4])}. Сверху вниз ценность задачи для банков — ${r0(MK.pool_bank[1])} миллионов, оценки сходятся.`);
  }

  // ---------- 5. Клиенты и сегменты ----------
  {
    const s = slide("Контент", "Питч", "КЛИЕНТЫ И СЕГМЕНТЫ", "Покупает владелец процесса для компаний-клиентов, работает сотрудник проверки, ИБ и юрист могут остановить сделку",
      "Роли — пять интервью с представителями банков под NDA, обобщённо; цены — базовый сценарий финансовой модели, лист «Допущения»");
    const TAG = {
      user: ["пользователь", TINT.blue, HEX.accent1],
      buyer: ["покупатель", "E2F4EB", "0B6B44"],
      veto: ["может остановить", "FDE6E7", "A3161B"],
      infl: ["влияет", "E8ECF3", "3B4864"],
    };
    const roles = [
      ["UserCheck", "Сотрудник проверки", "user", "одно окно вместо трёх источников; спорный пакет приходит с досье и сроком"],
      ["Briefcase", "Владелец процесса", "buyer", `онбординг компаний быстрее: ≈${UNIT.mandat} ₽ за проверку против ≈${UNIT.manual} ₽ вручную, окупаемость за ${PAYBACK}`],
      ["Lock", "Безопасность (ИБ)", "veto", `ядро в контуре банка без внешней сети; ${READY.ok} из ${READY.all} пунктов чек-листа закрыты тестами`],
      ["Gavel", "Юрист банка", "veto", "у каждого правила норма закона; правило вводит в силу подпись юриста банка"],
      ["Siren", "Антифрод и ДБО", "infl", "признаки захвата видны до платежа; допуск платежа по OpenID AuthZEN"],
    ];
    const LW = 7.3, rg = 0.12, rh = (BOTTOM - TOP - 4 * rg) / 5;
    roles.forEach(([ic, name, tag, text], i) => {
      const y = TOP + i * (rh + rg);
      card(s, L, y, LW, rh);
      tile(s, L + 0.2, y + (rh - 0.48) / 2, 0.48, ic);
      T(s, name, L + 0.85, y + 0.12, 2.6, 0.34, { size: 12.5, bold: true, color: C.text2, valign: "middle" });
      chip(s, L + 0.85, y + 0.52, TAG[tag]);
      T(s, text, L + 3.55, y, LW - 3.75, rh, { size: 11, color: C.text1, valign: "middle" });
    });
    const x2 = L + LW + GAP, w2 = R - x2;
    table(s, ["Уровень банков", "Банков", "Подписка в год", "Внедрение"], [
      ["1 · системно значимые", String(MK.banks_t1[1]), `${comma(U.sub_t1[1], 2)} млн ₽`, `${U.impl_t1[1]} млн ₽`],
      ["2 · крупные и средние", String(MK.banks_t2[1]), `${comma(U.sub_t2[1], 2)} млн ₽`, `${U.impl_t2[1]} млн ₽`],
      ["3 · через партнёра", String(MK.banks_t3[1]), `${comma(MK.price_t3[1], 1)} млн ₽`, "в цене"],
    ], x2, TOP, w2, [1.74, 0.76, 1.07, w2 - 3.57], { size: 10.5, headH: 0.46, rowH: 0.44 });
    const yc = TOP + 0.46 + 3 * 0.44 + 0.2, hc = (BOTTOM - yc - 0.2) / 2;
    [
      ["Ранний последователь", "hypo", "Цифровой банк для бизнеса с большим потоком представителей компаний и МЧД — такой, как Точка: проверка нужна при каждом добавлении пользователя интернет-банка"],
      ["Сценарий использования", null, "Директор ООО выдаёт бухгалтеру МЧД на подпись платежей. «Мандат» сверяет МЧД, ЕГРЮЛ и устав на дату операции, а после выдачи прав следит за сменой директора и сроком доверенности"],
    ].forEach(([head, kind, text], i) => {
      const y = yc + i * (hc + 0.2);
      card(s, x2, y, w2, hc, i ? {} : { fill: TINT.blue, line: TINT.blueLine, shadow: false });
      T(s, head, x2 + 0.25, y + 0.14, w2 - 1.6, 0.3, { size: 12.5, bold: true, color: C.text2, valign: "middle" });
      if (kind) chip(s, x2 + w2 - 1.18, y + 0.17, kind);
      T(s, text, x2 + 0.25, y + 0.5, w2 - 0.5, hc - 0.58, { size: 11, color: C.text1 });
    });
    s.addNotes("[1:15–1:35] Кто покупает. Платит владелец процесса для компаний-клиентов, работает сотрудник проверки, а ИБ и юрист могут остановить сделку, поэтому у нас контур банка и норма у каждого правила. Ранний последователь — цифровой банк для бизнеса с большим потоком представителей, такой, как Точка.");
  }

  // ---------- 6. Проблема и альтернативы ----------
  {
    const s = slide("Контент", "Питч", "ПРОБЛЕМА И АЛЬТЕРНАТИВЫ", `Право подписи меняется со временем, а сверяют его вручную: одна операция без согласия стоит компании ${AVG_Q3}`,
      "Банк России, обзоры инцидентов при переводе денежных средств, I–III кв. 2026 (III кв. — предварительные данные), таблицы по юрлицам; РБК, 22.10.2026 — случай «ЭОС» по версии компании; затраты — базовый сценарий модели");
    const h1 = 1.95, c1 = 3.55, c3 = W - 2 * c1 - 2 * GAP;
    const cards = [
      ["III квартал 2026", AVG_Q3, `средняя операция без согласия против компании: ${CBR.q3.ops} ${plural(CBR.q3.ops, "операция", "операции", "операций")} на ${r0(CBR.q3.lossMln)} млн ₽`, c1],
      ["Девять месяцев 2026", `≈${comma(CBR.m9.lossMln / 1000, 1)} млрд ₽`, `похищено у юрлиц, ${ruNum(CBR.m9.ops)} ${plural(CBR.m9.ops, "операция", "операции", "операций")}; по счетам вернули ${comma(CBR.q3.refundAccounts, 1)}% (III кв.)`, c1],
    ];
    cards.forEach(([head, v, text, w], i) => {
      const x = L + i * (c1 + GAP);
      card(s, x, TOP, w, h1);
      T(s, head, x + 0.25, TOP + 0.16, w - 1.3, 0.28, { size: 11.5, bold: true, color: TINT.text2, valign: "middle" });
      chip(s, x + w - 0.75, TOP + 0.18, "fact");
      T(s, v, x + 0.25, TOP + 0.5, w - 0.5, 0.6, { size: 28, bold: true, color: C.accent1, valign: "middle" });
      T(s, text, x + 0.25, TOP + 1.14, w - 0.5, h1 - 1.22, { size: 11, color: TINT.text2 });
    });
    const x3 = L + 2 * (c1 + GAP);
    card(s, x3, TOP, c3, h1, { fill: "FDE6E7", line: "F6C4C6", shadow: false });
    tile(s, x3 + 0.25, TOP + 0.2, 0.46, "Siren", { fill: "FFFFFF" });
    T(s, "«ЭОС»: 10 дней с чужим гендиректором", x3 + 0.85, TOP + 0.2, c3 - 1.05, 0.46, { size: 13.5, bold: true, color: "A3161B", valign: "middle" });
    T(s, "По версии компании (РБК, 22.10.2026), 09.10 в ЕГРЮЛ внесли неизвестного ей директора, 19.10 прежних руководителей восстановили. Сверка «на сегодня» такое пропускает", x3 + 0.25, TOP + 0.8, c3 - 0.5, h1 - 0.9, { size: 11.5, color: C.text1 });
    table(s, ["Чем заменяют сегодня", "Чего не хватает", "Цена или риск"], [
      ["Ручная сверка МЧД, выписки ЕГРЮЛ и устава", "смена директора между обращениями остаётся незамеченной; решение — на опыте сотрудника", `≈${UNIT.manual} ₽ за проверку`],
      ["Статус МЧД в реестре ФНС", "«действует» не значит «покрывает эту операцию»: подписант, передоверие, устав и смена руководителя — вне статуса", "ложное «да» на операции"],
      ["Досье компании: Контур.Фокус, СПАРК", "данные о компании, а не решение о полномочии на операцию", "ручная сверка остаётся"],
      ["Собственная разработка банка", "правила надо сопровождать при каждой смене норм и формата МЧД", `≈${one(BANK.build_annual[1])} млн ₽ в год против ≈${one(BANK.buy_annual[1])} млн ₽ в год при покупке`],
    ], L, TOP + h1 + GAP, W, [3.3, 6.0, W - 9.3], { size: 11, headH: 0.4, rowH: 0.6, highlight: undefined });
    s.addNotes(`[1:35–1:55] Проблема. Право подписи складывается из доверенности, выписки ЕГРЮЛ и устава и меняется со временем. В октябре у «ЭОС» десять дней значился чужой директор, а сверка «на сегодня» такое пропускает. Одна операция без согласия стоит компании около ${LOSS_K} тысяч рублей.`);
  }

  // ---------- 7. Решение и продукт ----------
  {
    const s = slide("Контент", "Питч", "РЕШЕНИЕ И ПРОДУКТ", "«Мандат» сводит МЧД, ЕГРЮЛ и устав на дату операции и даёт один из четырёх ответов с нормой и полем документа",
      `Скриншот — карточка вердикта демо-кейса 14 на сайте konkovdv.github.io/Mandat; цена — базовый сценарий модели; скорость и качество — прогон ${N.asOf}`);
    const meta = await require("sharp")(path.join(ASSETS, "demo-card-14.jpg")).metadata();
    const iw = 6.0, ih = (iw * meta.height) / meta.width, fw = iw + 0.12, fh = ih + 0.12;
    card(s, L, TOP, fw, fh, { name: "Рамка скриншота" });
    s.addImage({ path: path.join(ASSETS, "demo-card-14.jpg"), x: L + 0.06, y: TOP + 0.06, w: iw, h: ih, altText: "Скриншот карточки вердикта демо-кейса 14: вердикт, норма закона и поле документа, на котором держится ответ" });
    const x2 = L + fw + GAP, w2 = R - x2, cw = (w2 - 0.15) / 2, vh = 0.92;
    [
      ["ok", "полномочие есть на дату операции"],
      ["no", "полномочия нет — с нормой и полем документа"],
      ["rv", "спорное: сотруднику, с досье и сроком"],
      ["nd", "источник молчит: в «да» это не превращается"],
    ].forEach(([k, text], i) => {
      const x = x2 + (i % 2) * (cw + 0.15), y = TOP + Math.floor(i / 2) * (vh + 0.14);
      card(s, x, y, cw, vh, { shadow: false });
      pill(s, x + 0.15, y + 0.14, k, { size: 9, h: 0.3 });
      T(s, text, x + 0.15, y + 0.5, cw - 0.3, 0.36, { size: 10.5, color: C.text1, valign: "middle" });
    });
    const ys = TOP + 2 * vh + 0.14 + 0.2, hs = TOP + fh - ys, sw = (w2 - 0.4) / 3;
    [
      [`≈${UNIT.mandat} ₽`, `за проверку против ≈${UNIT.manual} ₽ вручную`, "calc"],
      [N.medianMs, "медиана расчёта правил на кейс, без сети", "measure"],
      [`${N.falseConfirmed} из ${N.negatives}`, "ложных «подтверждено» на ловушках", "measure"],
    ].forEach(([v, text, kind], i) => {
      const x = x2 + i * (sw + 0.2);
      card(s, x, ys, sw, hs);
      T(s, v, x + 0.2, ys + 0.14, sw - 0.4, 0.5, { size: 22, bold: true, color: C.accent1, valign: "middle" });
      T(s, text, x + 0.2, ys + 0.7, sw - 0.4, hs - 1.1, { size: 10.5, color: C.text1 });
      chip(s, x + 0.2, ys + hs - 0.36, kind);
    });
    const yb = TOP + fh + 0.18;
    band(s, L, yb, W, BOTTOM - yb, "Секрет — граф полномочий на дату: МЧД, передоверие, смена директора и устав на одной оси времени. Поэтому одна и та же МЧД в разные дни получает разные ответы — в демо-кейсе 14 все четыре", { icon: "Waypoints", size: 13 });
    s.addNotes("[1:55–2:15] Решение. «Мандат» сводит доверенность, выписку и устав на дату операции и даёт один из четырёх ответов, к каждому — норма и поле документа. Неизвестное в «да» не превращается. Секрет — граф полномочий во времени: одна доверенность в разные дни получает разные ответы.");
  }

  // ---------- 8. Технология ----------
  {
    const s = slide("Контент", "Питч", "ТЕХНОЛОГИЯ", "Решают правила, а не модель: детерминированное ядро ставится в контур банка, у каждого вывода — норма и тест",
      `Архитектура — docs/ARCHITECTURE.md; скорость — scripts/bench.py, медиана ${N.medianMs} на кейс без сети; автотесты, покрытие и фаззинг — прогон ${N.asOf}`);
    const fh = 3.45, iw = 3.15, cx = L + iw + 0.55, cwid = 4.1, ox = cx + cwid + 0.55, ow = R - ox;
    const lane = (x, w, head, items) => {
      T(s, head, x, TOP, w, 0.3, { size: 12.5, bold: true, color: TINT.text2, valign: "middle" });
      const rh = (fh - 0.4 - 4 * 0.08) / 5;
      items.forEach(([ic, text], i) => {
        const y = TOP + 0.4 + i * (rh + 0.08);
        card(s, x, y, w, rh, { shadow: false });
        tile(s, x + 0.12, y + (rh - 0.38) / 2, 0.38, ic);
        T(s, text, x + 0.62, y, w - 0.72, rh, { size: 11, color: C.text1, valign: "middle" });
      });
    };
    lane(L, iw, "Источники", [
      ["FileText", "МЧД и передоверия, XML"], ["Database", "реестр МЧД ФНС: статус"], ["Landmark", "ЕГРЮЛ: руководитель и история"],
      ["BookOpen", "устав: ограничения сделок"], ["Gavel", "сведения о банкротстве"],
    ]);
    lane(ox, ow, "Результат для банка", [
      ["ScrollText", "отчёт: вердикт, норма, поле документа"], ["Fingerprint", "удостоверение со статусом и отзывом"], ["GitBranch", "журнал с доказательством включения"],
      ["Plug", "допуск платежа для ДБО по OpenID AuthZEN"], ["BellRing", "наблюдение за ЕГРЮЛ, реестром и сроками МЧД"],
    ]);
    darkCard(s, cx, TOP + 0.4, cwid, fh - 0.4);
    T(s, "Ядро «Мандата»", cx + 0.3, TOP + 0.58, cwid - 0.6, 0.4, { size: 16, bold: true, color: C.background1, valign: "middle" });
    bullets(s, [
      `${RULES}: у каждого норма, следующий шаг и тест`,
      "граф полномочий на дату операции",
      "строгий профиль: нет ответа источника — нет «да»",
      "ИИ только подсказывает факты из устава, вердикт выносят правила",
      "решение и его основание пишутся в журнал",
    ], cx + 0.3, TOP + 1.1, cwid - 0.55, fh - 1.25, { size: 12, psa: 6, color: C.background1 });
    const my = TOP + 0.4 + (fh - 0.4) / 2;
    arrow(s, L + iw + 0.08, my, 0.4, HEX.accent1, 2);
    arrow(s, cx + cwid + 0.08, my, 0.4, HEX.accent1, 2);
    const fy = TOP + fh + 0.22, fhh = BOTTOM - fy, fw = (W - 3 * 0.2) / 4;
    [
      [String(N.tests), `${plural(N.tests, "автотест", "автотеста", "автотестов")}, покрытие ${COVER}; CI — Linux и Windows`],
      [FUZZ_TXT, "мутаций в фаззинге и сверка с движком Cedar"],
      ["MIT", "открытый код: банк проверяет ядро сам и не зависит от поставщика"],
      [N.version, "релиз с подписью Sigstore; числа презентации — из его прогона"],
    ].forEach(([v, text], i) => {
      const x = L + i * (fw + 0.2);
      card(s, x, fy, fw, fhh);
      T(s, v, x + 0.22, fy + 0.12, fw - 0.44, 0.46, { size: 20, bold: true, color: C.accent1, valign: "middle" });
      T(s, text, x + 0.22, fy + 0.6, fw - 0.44, fhh - 0.68, { size: 10.5, color: C.text1 });
    });
    s.addNotes(`[2:15–2:35] Технология. Решают правила, а не модель: ${RULES}, у каждого норма и тест. На входе доверенность, реестр, ЕГРЮЛ, устав и сведения о банкротстве, на выходе отчёт, журнал, удостоверение и допуск платежа. Ядро ставится в контур банка, код открыт. Подпись релиза Sigstore подтверждает сборку из main; это не ЭП по 63-ФЗ и не ГОСТ.`);
  }

  // ---------- 9. Конкуренты ----------
  {
    const s = slide("Контент", "Питч", "КОНКУРЕНТЫ", "Реестр, ЭДО и сервисы данных отвечают про документ и компанию, «Мандат» — про право на операцию в этот день",
      "Открытые описания продуктов на 13.10.2026, 28.10.2026, 22.11.2026 и 13.12.2026 — docs/COMPETITORS.md; «купить или сделать» — финансовая модель, лист «Эффект для банка»");
    table(s, ["Что уже есть", "На какой вопрос отвечает", "Что добавляет «Мандат»"], [
      ["Реестр МЧД ФНС и API к нему: Астрал, МИГ24", "действует ли доверенность и что в ней записано", "берёт статус на вход и сверяет его с ЕГРЮЛ, уставом и операцией"],
      ["ЭДО: Контур.Диадок, Saby (СБИС), Такском, 1С-ЭДО; выпуск МЧД", "подписан ли документ и действует ли доверенность подписанта", "проверяет право на операцию банка, а не подпись под документом"],
      ["Данные о компаниях: Контур.Фокус, СПАРК", "кто компания и что в ней изменилось", "ставит смену директора на одну ось времени с доверенностью и уставом"],
      ["Проверка компаний (KYB): Sumsub", "компания и директор по реестру, сроки документов", "решает, вправе ли представитель провести эту операцию"],
      ["Signicat и UC: Нидерланды и Швеция", "кто и в каком сочетании может подписать за компанию", "то же для российской МЧД — с нормой закона, журналом и удостоверением"],
      ["Правила в АБС и ДБО, ручная проверка", "проверка по опыту сотрудника и жёстким правилам", "норма и поле документа у каждого вывода, решение в журнале"],
    ], L, TOP, W, [3.55, 3.95, W - 7.5], { size: 11.5, highlight: 2, headH: 0.44, rowH: 0.56 });
    const bh = 0.8;
    band(s, L, BOTTOM - bh, W, bh, `Главный конкурент — собственная разработка банка: ≈${one(BANK.build_annual[1])} млн ₽ в год против ≈${one(BANK.buy_annual[1])} млн ₽ в год при покупке, базовый сценарий. Сервисы данных для «Мандата» — источники, а не соперники`, { icon: "Puzzle", size: 13, fill: TINT.blue, color: C.text2, tile: "FFFFFF", shadow: false, bold: true });
    s.addNotes(`[2:35–2:55] Конкуренты. Реестр, ЭДО и сервисы данных отвечают про документ и компанию, а мы — про право на эту операцию сегодня, поэтому они для нас источники. Главный конкурент — собственная разработка банка: в базовом сценарии она дороже покупки почти вдвое.`);
  }

  // ---------- 10. Конкурентные преимущества ----------
  {
    const s = slide("Контент", "Питч", "КОНКУРЕНТНЫЕ ПРЕИМУЩЕСТВА", "Преимущества держатся на механизме, а не на обещании, и у каждого есть проверяемое доказательство",
      `Доказательства — прогон ${N.asOf}: корпус из ${N.cases} кейсов, сценарий mandat showcase, ответы ядра по датам для демо-кейса 14; правила — docs/RULES.md`);
    const c1 = 2.85, c2 = 4.25, ax = 0.45, c3 = W - 0.5 - c1 - c2 - ax, bh = 0.8;
    [["Преимущество", L + 0.25, c1], ["Механизм", L + 0.25 + c1, c2], ["Доказательство", L + 0.25 + c1 + c2 + ax, c3]]
      .forEach(([t, x, w]) => T(s, t, x, TOP, w, 0.28, { size: 11, bold: true, color: TINT.text2, valign: "middle" }));
    const rows = [
      ["Ответ на дату операции", "граф полномочий: МЧД, передоверие, ЕГРЮЛ и устав на одной оси времени", "демо-кейс 14: одна и та же МЧД в разные дни получает все четыре ответа"],
      ["Ноль ложных «да» на ловушках", "строгий профиль: нет ответа источника — «недостаточно данных», а не «да»", `${N.falseConfirmed} из ${N.negatives} ловушек ${N.negativeTypes} видов; верхняя граница 95% — ${N.fcUpper}`],
      ["Доказательство для юриста и аудитора", "норма и поле документа у каждого вывода; журнал с доказательством включения; удостоверение с отзывом", `сценарий захвата: ${SHOW.steps.length} ${plural(SHOW.steps.length, "шаг", "шага", "шагов")} одной командой — от проверки до отказа платежу, журнал цел`],
      ["Правила сопровождаются", `${RULES} с нормой, следующим шагом и тестом; в силу правило вводит подпись юриста`, "смена норм — обновление пакета правил, а не переписывание систем банка"],
    ];
    const ry0 = TOP + 0.36, rg = 0.1, rh = (BOTTOM - bh - GAP - ry0 - 3 * rg) / 4;
    rows.forEach(([head, how, proof], i) => {
      const y = ry0 + i * (rh + rg);
      card(s, L, y, W, rh);
      T(s, head, L + 0.25, y, c1 - 0.2, rh, { size: 13, bold: true, color: C.accent1, valign: "middle" });
      T(s, how, L + 0.25 + c1, y, c2 - 0.2, rh, { size: 11.5, color: TINT.text2, valign: "middle" });
      arrow(s, L + 0.25 + c1 + c2 - 0.08, y + rh / 2, ax - 0.12, HEX.accent1, 1.5);
      T(s, proof, L + 0.25 + c1 + c2 + ax, y, c3, rh, { size: 11.5, color: C.text1, valign: "middle", bold: true });
    });
    band(s, L, BOTTOM - bh, W, bh, "Стратегия: реестр и сервисы данных — источники через адаптеры, ЭДО и ДБО — партнёры для встройки; против собственной разработки банка — цена, срок и готовые правила", { icon: "Route", size: 13.5, bold: true });
    s.addNotes(`[2:55–3:15] Почему нас трудно повторить. Ответ на дату даёт граф полномочий во времени. Строгий профиль дал ноль ложных «да» на ${N.negatives} ловушках. У каждого вывода норма, журнал и удостоверение с отзывом. А пакет правил мы сопровождаем, когда меняются нормы.`);
  }

  // ---------- 11. Почему сейчас ----------
  {
    const s = slide("Контент", "Питч", "ПОЧЕМУ СЕЙЧАС", "Доверенностей втрое больше, требования меняются каждые полгода, а с 01.09.2027 вводится единая форма МЧД",
      "63-ФЗ в ред. 476-ФЗ; приказ Банка России № ОД-2506; приказ Минцифры № 1001; ФНС, 27.07.2026; emchd.ru, 10.2024; 315-ФЗ; Банк России, обзоры инцидентов за I–III кв. 2026; 115-ФЗ, ст. 7; Положение Банка России № 499-П; FATF, Рекомендация 10; Регламент (ЕС) 2024/1624; Signicat");
    const lw = 6.3;
    card(s, L, TOP, lw, BOTTOM - TOP);
    T(s, "Россия: требования обновляются", L + 0.3, TOP + 0.18, lw - 0.6, 0.32, { size: 13, bold: true, color: TINT.text2, valign: "middle" });
    const ev = [
      ["01.09.2024", "представитель юрлица подписывает своей КЭП с МЧД", 0],
      ["01.01.2026", "12 признаков операций без согласия вместо 6", 0],
      ["01.02.2026", "новые реквизиты МЧД: СНИЛС и ИНН представителя", 0],
      ["01.03.2026", "реестр ФНС ищет МЧД по номеру и ИНН сторон", 0],
      ["27.07.2026", "в реестре ФНС больше 5 млн МЧД", 0],
      ["01.09.2027", "единая форма МЧД по 315-ФЗ", 1],
    ];
    const gy = TOP + 0.6, hh = BOTTOM - gy - 0.2, lx = L + 1.6, step = hh / ev.length, y0 = gy + (step - 0.28) / 2;
    vline(s, lx + 0.07, y0 + 0.14, step * (ev.length - 2), TINT.blueLine, 2);
    vline(s, lx + 0.07, y0 + 0.14 + step * (ev.length - 2), step, TINT.blueLine, 2, "dash");
    ev.forEach(([d, t, fut], i) => {
      const y = y0 + i * step;
      T(s, d, L + 0.2, y, 1.25, 0.28, { size: 12, bold: true, color: fut ? HEX.dk2 : C.accent1, align: "right", valign: "middle" });
      s.addShape(pres.shapes.OVAL, { x: lx, y: y + 0.07, w: 0.14, h: 0.14, fill: { color: fut ? "FFFFFF" : HEX.accent1 }, line: { color: fut ? HEX.dk2 : HEX.accent1, width: 1.5 }, objectName: "Точка шкалы" });
      T(s, fut ? [{ text: t, options: { bold: true } }, { text: " · впереди", options: { color: HEX.accent1 } }] : t, lx + 0.34, y - 0.09, lw - (lx - L) - 0.5, 0.46, { size: 12, color: C.text1, valign: "middle" });
    });
    const x2 = L + lw + GAP, w2 = R - x2, rg = 0.2, ch = (BOTTOM - TOP - 2 * rg) / 3;
    [
      ["×3", "МЧД в реестре ФНС за два года: ≈1,6 млн в 10.2024 и больше 5 млн в 07.2026", "fact"],
      [`≈${comma(CBR.m9.lossMln / 1000, 1)} млрд ₽`, `похищено у юрлиц за девять месяцев 2026 года; по счетам компаниям вернули ${comma(CBR.q3.refundAccounts, 1)}% (III кв.)`, "fact"],
      ["499-П", "115-ФЗ, ст. 7, и 499-П: банк идентифицирует представителя клиента и фиксирует документ о его полномочиях. Того же требуют FATF (Рек. 10) и Регламент ЕС 2024/1624; в ЕС это уже продукт, например Signicat", "fact"],
    ].forEach(([v, text, kind], i) => {
      const y = TOP + i * (ch + rg);
      card(s, x2, y, w2, ch, i === 2 ? { fill: TINT.blue, line: TINT.blueLine, shadow: false } : {});
      T(s, v, x2 + 0.25, y + 0.18, 1.75, 0.66, { size: i === 1 ? 20 : 26, bold: true, color: C.accent1, valign: "middle" });
      chip(s, x2 + 0.27, y + 0.95, kind);
      T(s, text, x2 + 2.1, y + 0.16, w2 - 2.35, ch - 0.3, { size: 11.5, color: C.text1, valign: "middle" });
    });
    s.addNotes("[3:15–3:30] Почему сейчас. Доверенностей в реестре за два года стало втрое больше, больше пяти миллионов. Требования меняются каждые полгода, а с сентября 2027 года вводится единая форма МЧД. В мире проверка полномочий представителя уже отдельный продукт. По 499-П банк по-прежнему идентифицирует представителя клиента.");
  }

  // В тексте выступления — «больше трёх тысяч автотестов», а не точное число: заметки уходят в SPEAKER_NOTES.md,
  // где lint_claims сверяет числа с evidence.json точно, и текст не устаревает с каждым новым тестом.
  const THOUSANDS = ["", "тысячи", "двух тысяч", "трёх тысяч", "четырёх тысяч", "пяти тысяч"][Math.floor(N.tests / 1000)];
  if (!THOUSANDS) throw new Error(`число автотестов ${N.tests}: допишите словесную форму тысяч`);
  // ---------- 12. Трекшн ----------
  {
    const s = slide("Контент", "Питч", "ТРЕКШН", `За два месяца — от первой версии до подписанного ${N.version}; пять интервью с представителями банков подтвердили задачу`,
      `Релизы — CHANGELOG.md; интервью — docs/discovery/INTERVIEWS.md, под NDA, обобщённо; числа о продукте — прогон ${N.asOf}; ворота G0–G1 — план внедрения в пакете аналитики`);
    const steps = [
      ["10.2026 · MVP", 1, [`${DEMOS}: отчёт, журнал, удостоверения`, "пакет аналитики и видео-демо"]],
      ["11.2026 · допуск для ДБО", 1, ["подпись юриста под правилом", "допуск платежа и захват до платежа", "шифрование хранилища, журнал чтений", "сайт с демо в браузере", "пять интервью с банками"]],
      [`${LAST.slice(3)} · релиз ${N.version}`, 1, [`${TESTS}, покрытие ${COVER}`, `корпус из ${N.cases} кейсов: ${N.falseConfirmed} ложных «да»`, `${READY.ok} из ${READY.all} пунктов защиты данных закрыты тестами`]],
      ["I кв. 2027 · дальше", 0, ["протокол пилота с владельцем процесса в банке — G0", "от 300 обезличенных пакетов, адаптеры и СКЗИ — G1, ≈01.03.2027"]],
    ];
    const cw = (W - 3 * GAP) / 4, ch = 3.05;
    steps.forEach(([head, done, items], i) => {
      const x = L + i * (cw + GAP);
      card(s, x, TOP, cw, ch, done ? {} : { fill: "FFF8E8", line: "F5D79A", shadow: false });
      s.addShape(pres.shapes.RECTANGLE, { x: x + 0.22, y: TOP + 0.2, w: 0.5, h: 0.07, fill: { color: done ? HEX.accent3 : HEX.accent4 }, line: { type: "none" }, objectName: "Метка этапа" });
      chip(s, x + cw - 1.0, TOP + 0.13, done ? ["сделано", "E2F4EB", "0B6B44"] : ["дальше", "FFF1D4", "7A4E00"], { label: undefined });
      T(s, head, x + 0.22, TOP + 0.42, cw - 0.4, 0.5, { size: 14, bold: true, color: C.text2, valign: "middle" });
      bullets(s, items, x + 0.24, TOP + 1.02, cw - 0.42, ch - 1.1, { size: 11.5, psa: 6 });
    });
    const yb = TOP + ch + GAP, hb = BOTTOM - yb, bw = (W - GAP) / 2;
    card(s, L, yb, bw, hb, { fill: "E2F4EB", line: "BFE3CF", shadow: false });
    tile(s, L + 0.25, yb + 0.22, 0.46, "Users", { fill: "FFFFFF" });
    T(s, "Интервью подтвердили все четыре гипотезы", L + 0.85, yb + 0.22, bw - 1.1, 0.46, { size: 13.5, bold: true, color: "0B6B44", valign: "middle" });
    T(s, "Ручная сверка долгая; смена директора — риск, с которым банки сталкивались; события между обращениями клиента не видны; собеседники готовы обсуждать проверку в теневом режиме", L + 0.25, yb + 0.78, bw - 0.5, hb - 0.86, { size: 11.5, color: C.text1 });
    card(s, L + bw + GAP, yb, bw, hb, { fill: "FFF8E8", line: "F5D79A", shadow: false });
    tile(s, L + bw + GAP + 0.25, yb + 0.22, 0.46, "TriangleAlert", { fill: "FFFFFF" });
    T(s, "Чего ещё нет", L + bw + GAP + 0.85, yb + 0.22, bw - 1.1, 0.46, { size: 13.5, bold: true, color: "7A4E00", valign: "middle" });
    T(s, "Выручки и договоров: 2025 и 2026 годы — 0 ₽. Минуты на кейс и потери остаются допущениями модели: их измерит пилот, который мы предлагаем Точке", L + bw + GAP + 0.25, yb + 0.78, bw - 0.5, hb - 0.86, { size: 11.5, color: C.text1 });
    s.addNotes(`[3:30–3:50] Трекшн. За два месяца мы прошли от первой версии до подписанного ${N.version}: больше ${THOUSANDS} автотестов, ноль ложных «да» на ловушках, допуск платежа и сайт с демо. Пять интервью с банками подтвердили задачу. Выручки и пилота пока нет — пилот и предлагаем.`);
  }

  // ---------- 13. Бизнес-модель и юнит-экономика ----------
  {
    const s = slide("Контент", "Питч", "БИЗНЕС-МОДЕЛЬ", `Банк платит подписку и за внедрение: один банк приносит ${one(U.arpa[1])} млн ₽ в год при валовой марже ${pct(U.gm[1], 0)}`,
      `Финансовая модель, листы «Допущения» и «Юнит-экономика», базовый сценарий, ${YN} год; эффект для банка — лист «Эффект для банка»: разовые затраты банка окупаются за ${months(BANK.payback_cash[0])}, ${PAYBACK} и ${months(BANK.payback_cash[2])} в трёх сценариях; ≈${UNIT.mandat} ₽ — при лицензии без НДС после включения в реестр российского ПО`);
    const bh = 0.62, ch = BOTTOM - TOP - bh - GAP, c1 = 3.85, c2 = 4.9, c3 = W - c1 - c2 - 2 * GAP;
    // Как платит банк.
    card(s, L, TOP, c1, ch);
    T(s, "Как платит банк", L + 0.25, TOP + 0.16, c1 - 1.6, 0.32, { size: 13.5, bold: true, color: C.text2, valign: "middle" });
    chip(s, L + c1 - 1.27, TOP + 0.2, "assume");
    T(s, `Подписка: фиксированная часть по уровню банка и ${MODEL.calc[1].const.price_client} ₽ в год за клиента-юрлицо. Внедрение — разово`, L + 0.25, TOP + 0.58, c1 - 0.5, 0.6, { size: 11, color: C.text1 });
    table(s, ["Уровень", "Подписка", "Внедрение"], [
      ["1", `${comma(U.sub_t1[1], 2)} млн ₽`, `${U.impl_t1[1]} млн ₽`],
      ["2", `${comma(U.sub_t2[1], 2)} млн ₽`, `${U.impl_t2[1]} млн ₽`],
      ["3 (партнёр)", `${comma(MK.price_t3[1], 1)} млн ₽`, "в цене"],
    ], L + 0.25, TOP + 1.26, c1 - 0.5, [1.3, 1.05, c1 - 0.5 - 2.35], { size: 10.5, headH: 0.36, rowH: 0.36 });
    bullets(s, [
      `+${pct(U.expansion[1], 0)} в год к подписке — новые операции в банке`,
      `оплата — через ${K.ar_days} дней после акта`,
      "окончательную цену фиксируем после пилота, от измеренного эффекта",
    ], L + 0.25, TOP + 2.82, c1 - 0.5, ch - 2.9, { size: 11, psa: 5 });
    // Юнит-экономика одного банка.
    const x2 = L + c1 + GAP;
    card(s, x2, TOP, c2, ch);
    T(s, "Юнит-экономика банка", x2 + 0.25, TOP + 0.16, c2 - 1.6, 0.32, { size: 13.5, bold: true, color: C.text2, valign: "middle" });
    chip(s, x2 + c2 - 1.35, TOP + 0.2, "calc");
    const tw = (c2 - 0.5 - 0.2) / 2, th = (ch - 0.66 - 0.2 - 2 * 0.14) / 3;
    [
      [`${one(U.arpa[1])} млн ₽`, "выручка с банка в год (ARPA)"],
      [pct(U.gm[1], 0), `маржа; обслуживание ${comma(U.serve[1], 2)} млн ₽ в год`],
      [`${comma(U.cac[1], 2)} млн ₽`, "привлечение банка (CAC)*"],
      [`${U.lifetime[1]} ${plural(U.lifetime[1], "год", "года", "лет")}`, "срок работы банка с «Мандатом»"],
      [`${one(U.ltv[1])} млн ₽`, "ценность банка за срок (LTV)"],
      [`${r0(U.ltv_cac[1])}×`, `LTV/CAC; CAC окупается за ${comma(U.payback[1], 1)} месяца`],
    ].forEach(([v, text], i) => {
      const x = x2 + 0.25 + (i % 2) * (tw + 0.2), y = TOP + 0.66 + Math.floor(i / 2) * (th + 0.14);
      card(s, x, y, tw, th, { fill: TINT.soft, line: null, shadow: false });
      T(s, v, x + 0.15, y + 0.08, tw - 0.3, 0.44, { size: 19, bold: true, color: C.accent1, valign: "middle" });
      T(s, text, x + 0.15, y + 0.52, tw - 0.3, th - 0.58, { size: 10, color: C.text1 });
    });
    // Что получает банк.
    const x3 = x2 + c2 + GAP;
    darkCard(s, x3, TOP, c3, ch);
    T(s, "ЧТО ПОЛУЧАЕТ БАНК", x3 + 0.25, TOP + 0.2, c3 - 0.5, 0.28, { size: 10.5, bold: true, color: HEX.accent2, cs: 1.2, valign: "middle" });
    [
      [`≈${UNIT.mandat} ₽`, `за проверку против ≈${UNIT.manual} ₽ вручную`],
      [PAYBACK, "окупаемость разовых затрат банка"],
      [`${one(BANK.effect_cash[1])} млн ₽`, "денежный эффект в год для крупного банка"],
    ].forEach(([v, text], i) => {
      const y = TOP + 0.6 + i * 1.12;
      T(s, v, x3 + 0.25, y, c3 - 0.5, 0.46, { size: 21, bold: true, color: C.background1, valign: "middle" });
      T(s, text, x3 + 0.25, y + 0.48, c3 - 0.5, 0.5, { size: 11, color: TINT.ice });
    });
    band(s, L, BOTTOM - bh, W, bh, `* CAC — прямые расходы на продажи по модели. С окладами основателей и менеджера по продажам — ${comma(U.cac_full[1], 1)} млн ₽, LTV/CAC ${comma(U.ltv_cac_full[1], 1)}×, окупается за ${r0(U.payback_full[1])} ${plural(Math.round(U.payback_full[1]), "месяц", "месяца", "месяцев")}: оценка сверху. Цены и конверсии уточнит пилот`, { size: 11.5, fill: TINT.blue, color: C.text2, shadow: false });
    s.addNotes(`[3:50–4:10] Бизнес-модель. Банк платит подписку — фиксированную часть по уровню банка и ставку за клиента-юрлицо — и разово за внедрение. Один банк приносит около ${r0(U.arpa[1])} миллионов в год, валовая маржа ${r0(U.gm[1] * 100)} процента. Для банка проверка дешевле ручной, разовые затраты окупаются за ${PAYBACK}.`);
  }

  // ---------- 14. Каналы и выход на рынок ----------
  {
    const meet = Math.round(U.meetings[1]);
    const s = slide("Контент", "Питч", "КАНАЛЫ И GTM", `Продаём банку напрямую через владельца процесса: ${meet} ${plural(meet, "встреча", "встречи", "встреч")} дают ${U.pilots[1]} ${plural(U.pilots[1], "пилот", "пилота", "пилотов")} и ${U.deals[1]} ${plural(U.deals[1], "договор", "договора", "договоров")} к ${YN} году`,
      "Финансовая модель, лист «Юнит-экономика», воронка базового сценария: конверсии — гипотезы, цикл — допущение; расходы на продажи и найм — листы сценариев и «План»");
    const lw = 6.0, fh = 3.4;
    card(s, L, TOP, lw, fh);
    T(s, "Воронка базового сценария", L + 0.25, TOP + 0.16, lw - 1.6, 0.32, { size: 13.5, bold: true, color: C.text2, valign: "middle" });
    chip(s, L + lw - 1.1, TOP + 0.2, "hypo");
    const fx = L + 0.3, fmax = 2.7, fc = fx + fmax / 2;
    [
      [meet, `первых встреч с банками уровней 1 и 2`, 1],
      [U.pilots[1], `пилотов: ${pct(U.conv_meeting[1], 0)} встреч доходят до пилота`, U.pilots[1] / meet],
      [U.deals[1], `договоров к ${YN} году: ${pct(U.conv_pilot[1], 0)} пилотов`, U.deals[1] / meet],
    ].forEach(([v, text, share], i) => {
      const y = TOP + 0.68 + i * 0.74, bw = Math.max(0.62, fmax * share);
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: fc - bw / 2, y, w: bw, h: 0.58, rectRadius: 0.1, fill: { color: [HEX.dk2, HEX.accent1, HEX.accent2][i] }, line: { type: "none" }, objectName: `Ступень воронки: ${text}` });
      T(s, String(v), fc - bw / 2, y, bw, 0.58, { size: 18, bold: true, color: C.background1, align: "center", valign: "middle" });
      T(s, text, fx + fmax + 0.25, y, lw - fmax - 0.85, 0.58, { size: 11.5, color: C.text1, valign: "middle" });
    });
    T(s, [{ text: "Цикл: ", options: { bold: true } }, { text: `${U.cycle[1]} месяцев от первой встречи до договора` }], L + 0.3, TOP + fh - 0.5, lw - 1.9, 0.34, { size: 12, color: C.text2, valign: "middle" });
    chip(s, L + lw - 1.4, TOP + fh - 0.45, "assume");
    const ry = TOP + fh + 0.2;
    card(s, L, ry, lw, BOTTOM - ry, { fill: "FFF8E8", line: "F5D79A", shadow: false });
    T(s, [{ text: "Риск плана: ", options: { bold: true, color: "7A4E00" } }, { text: `${meet} ${plural(meet, "встреча", "встречи", "встреч")} — это ${pct(U.coverage[1], 0)} из ${U.target[1]} банков уровней 1 и 2. Снижаем: партнёры по ДБО и онбордингу, банки уровня 3 через партнёра, сервис для клиентов банка`, options: { breakLine: true } }, { text: "Консервативный сценарий: ", options: { bold: true, color: "7A4E00" } }, { text: `${pct(U.conv_meeting[0], 0)} встреч доходят до пилота, ${pct(U.conv_pilot[0], 0)} пилотов — до договора, цикл ${U.cycle[0]} ${plural(U.cycle[0], "месяц", "месяца", "месяцев")}: ${U.deals[0]} ${plural(U.deals[0], "договор", "договора", "договоров")} к ${YN} году` }],
      L + 0.25, ry, lw - 0.5, BOTTOM - ry, { size: 11.5, color: C.text1, valign: "middle" });
    const x2 = L + lw + GAP, w2 = R - x2, bh = 0.78, rg = 0.12, chh = (BOTTOM - TOP - bh - 0.2 - 3 * rg) / 4;
    [
      ["Target", "Прямые продажи", "владельцу процесса для компаний через инновационный офис или акселератор банка — как программа Точки"],
      ["Puzzle", "Партнёры", "идём к поставщикам ДБО, АБС и онбординга — BSS, ЦФТ, Диасофт, БИФИТ: встроить «Мандат» в их продукт"],
      ["Network", "Банки уровня 3", `через партнёра, ${comma(MK.price_t3[1], 1)} млн ₽ в год всё включено`],
      ["MonitorSmartphone", "Открытый код и демо", "сайт с демо в браузере, видео и код на GitHub: банк смотрит продукт до первой встречи"],
    ].forEach(([ic, head, text], i) => {
      const y = TOP + i * (chh + rg);
      card(s, x2, y, w2, chh);
      tile(s, x2 + 0.2, y + (chh - 0.46) / 2, 0.46, ic);
      T(s, head, x2 + 0.85, y + 0.08, w2 - 1.05, 0.3, { size: 12.5, bold: true, color: C.text2, valign: "middle" });
      T(s, text, x2 + 0.85, y + 0.38, w2 - 1.05, chh - 0.44, { size: 11, color: C.text1 });
    });
    band(s, x2, BOTTOM - bh, w2, bh, `На продажи — ${one(S.cost_sales[0])} млн ₽ в ${Y0} году и ${one(S.cost_sales[4])} млн ₽ в ${YN}-м. Менеджера по работе с банками нанимаем в ${salesYear} году, до этого продают основатели`, { size: 11.5 });
    s.addNotes(`[4:10–4:30] Как продаём. Напрямую владельцу процесса, через инновационные офисы банков, и через партнёров по ДБО. В базовом плане ${meet} встреч дают ${U.pilots[1]} пилота и ${U.deals[1]} договоров к ${YN} году, цикл — ${U.cycle[1]} месяцев. Риск виден честно: это почти все крупные банки, поэтому нужны партнёры.`);
  }

  // ---------- 15. Финансы ----------
  {
    const cum = MODEL.calc.map((c) => (typeof c.const.year_cum === "number" ? `в ${c.const.year_cum} году` : `${c.const.year_cum} года`));
    const CUM = cum.every((v) => v === cum[0]) ? `${cum[0]} во всех трёх сценариях` : `${cum.join(" / ")} по сценариям`;
    const s = slide("Контент", "Питч", "ФИНАНСЫ", `До ${YN} года — фаза инвестиций: выручка растёт до ${r0(S.revenue[4])} млн ₽, EBITDA выходит в плюс в ${K.year_ebitda} году`,
      `* NPV — ставка дисконтирования ${pct(K.discount, 0)}, с остаточной стоимостью; налог на прибыль ${pct(K.tax, 0)} — для аккредитованной ИТ-компании. Модель: листы сценариев и «Чувствительность»; факта по выручке нет, ${Y0}–${YN} — прогноз; вложения окупаются ${CUM}`);
    const cw = (W - 3.83) / YEARS.length;
    numTable(s, ["Базовый сценарий, млн ₽", ...YEARS.map(String)], [
      ["Банков с договором", ...S.banks.map(String)],
      ["Выручка", ...S.revenue.map(one)],
      ["EBITDA", ...S.ebitda.map((x) => signed(x))],
      ["Свободный денежный поток", ...S.fcf.map((x) => signed(x))],
      ["Накопленный денежный поток", ...S.cum.map((x) => signed(x))],
      ["Команда на конец года, человек", ...S.hc.map(String)],
    ], L, TOP, W, [3.83, ...YEARS.map(() => cw)], { size: 12, rowH: 0.39, bold: 1 });
    const y2 = TOP + 0.42 + 6 * 0.39 + GAP, sw = 7.45;
    numTable(s, ["Сценарий", `Банков к ${YN}`, `Выручка ${YN}`, "Нужно денег", "NPV*"], MODEL.calc.map((c, i) => [
      EFFECT_RAW.names[i], String(c.const.banks_2031), one(c.const.revenue_2031), one(c.const.funding), signed(c.const.npv_tv),
    ]), L, y2, sw, [2.15, 1.3, 1.3, 1.35, 1.35], { size: 11.5, rowH: 0.38, headH: 0.4, bold: 1 });
    const x3 = L + sw + GAP, w3 = R - x3, h3 = BOTTOM - y2;
    card(s, x3, y2, w3, h3, { fill: TINT.blue, line: TINT.blueLine, shadow: false });
    T(s, "Что делает NPV положительным", x3 + 0.25, y2 + 0.14, w3 - 0.5, 0.32, { size: 13, bold: true, color: C.text2, valign: "middle" });
    const late = MODEL.tornado.find((r) => r.id === "bank_delay");
    T(s, [
      { text: `Первый банк и ещё ${banks(UP.banks_t1_other)} уровня 1 к ${YN} году (${UP.when}): NPV +${one(UP.npv_tv)} млн ₽, IRR ${pct(UP.irr, 0)}, а денег нужно ${one(UP.funding)} млн ₽.`, options: { breakLine: true } },
      { text: `Риск: договор с первым банком на год позже — NPV ${signed(late.low)} млн ₽ вместо ${signed(K.npv_tv)}`, options: { color: "A3161B", breakLine: true } },
      { text: "Расчёт — лист модели «Пять банков уровня 1»", options: { color: C.text2, fontSize: 10 } },
    ], x3 + 0.25, y2 + 0.52, w3 - 0.5, h3 - 0.6, { size: 11.5, color: C.text1, psa: 6 });
    s.addNotes(`[4:30–4:50] Финансы. До ${YN} года — фаза инвестиций. Выручка растёт с ${r0(S.revenue[0])} до ${r0(S.revenue[4])} миллионов, EBITDA в плюс в ${K.year_ebitda} году, команда — с ${S.hc[0]} до ${S.hc[4]} человек. NPV при ставке ${r0(K.discount * 100)} процентов отрицательный, а с ${UP.banks_t1_other + 1} банками уровня 1 к ${YN} году он становится положительным.`);
  }

  // ---------- 16. Дорожная карта ----------
  {
    const s = slide("Контент", "Питч", "ДОРОЖНАЯ КАРТА", "Пилот — в первом полугодии 2027 года, эксплуатация — с ноября 2027-го; транши идут под пройденные ворота",
      "Ворота G0–G4 и критерии перехода — план внедрения в пакете аналитики; транши — денежный поток базового сценария модели; этапы — docs/ROADMAP.md");
    const cols = [
      ["G0", "Январь 2027", "у банка есть владелец процесса, протокол пилота готов"],
      ["G1", "≈01.03.2027", "правила подписаны юристом, от 300 пакетов, адаптеры и СКЗИ"],
      ["G2", "≈15.04.2027", "ноль ложных «да», эффект не ниже консервативного сценария: продолжать или остановить"],
      ["G3", "≈01.11.2027", "анализ уязвимостей, ГОСТ-подпись через СКЗИ, промышленные источники, допуск ДБО"],
      ["G4", "≈30.06.2028", "полгода эксплуатации без ложного «да», второй банк в переговорах"],
      ["Рост", `${YEARS[2]}–${YN}`, `банков с договором: ${S.banks[2]} → ${S.banks[4]}; новые операции в банке; сервис для клиентов банка`],
    ];
    const g = 0.15, cw = (W - 5 * g) / 6, ch = 2.55;
    cols.forEach(([k, d, text], i) => {
      const x = L + i * (cw + g), hl = i === 2;
      card(s, x, TOP, cw, ch, hl ? { fill: C.text2, line: null } : {});
      T(s, k, x + 0.2, TOP + 0.16, cw - 0.4, 0.46, { size: 20, bold: true, color: hl ? HEX.accent2 : C.accent1, valign: "middle" });
      T(s, d, x + 0.2, TOP + 0.62, cw - 0.4, 0.3, { size: 11.5, bold: true, color: hl ? C.background1 : C.text2, valign: "middle" });
      T(s, text, x + 0.2, TOP + 1.0, cw - 0.35, ch - 1.08, { size: 10.5, color: hl ? TINT.ice : C.text1 });
    });
    const ty = TOP + ch + 0.22, th = 0.66;
    card(s, L, ty, cw, th, { fill: TINT.soft, line: TINT.line, shadow: false, dash: "dash" });
    T(s, "до инвестиций", L + 0.1, ty, cw - 0.2, th, { size: 11, bold: true, color: TINT.text2, align: "center", valign: "middle" });
    const t1x = L + cw + g, t1w = 4 * cw + 3 * g;
    card(s, t1x, ty, t1w, th, { fill: HEX.accent1, line: null });
    T(s, `Транш 1 · ${one(TR1)} млн ₽ · ${Y0}–${YEARS[1]}: пилот, первый договор, эксплуатация, второй банк в переговорах`, t1x + 0.25, ty, t1w - 0.5, th, { size: 12.5, bold: true, color: C.background1, valign: "middle" });
    const t2x = L + 5 * (cw + g);
    card(s, t2x, ty, cw, th, { fill: HEX.accent2, line: null });
    T(s, `Транш 2 · ${one(TR2)} млн ₽`, t2x + 0.12, ty, cw - 0.24, th, { size: 12, bold: true, color: HEX.dk2, align: "center", valign: "middle" });
    const by = ty + th + 0.22;
    band(s, L, by, W, BOTTOM - by, "Стоп-критерий действует весь пилот: первое ложное «подтверждено» — остановка. После G3 — сервис «Мои полномочия» для клиентов банка и мандаты ИИ-агентов", { icon: "Flag", size: 13.5, bold: true });
    s.addNotes(`[4:50–5:10] Дорожная карта. Протокол пилота — до денег. Первый транш закрывает ${Y0} и ${YEARS[1]} годы: правила и данные к марту, решение по пилоту в апреле, эксплуатация с ноября, второй банк в переговорах к лету ${YEARS[1]} года. Второй транш — рост до ${banks(S.banks[4])}.`);
  }

  // ---------- 17. Команда ----------
  {
    const s = slide("Контент", "Питч", "КОМАНДА", "Двое основателей закрывают продукт, архитектуру и качество; команду растим под подписанные договоры",
      "Найм — план базового сценария модели, лист «План»; код и документы — github.com/KonkovDV/Mandat, лицензия MIT");
    const people = [
      ["dmitrij.jpg", { x: 64, y: 50, side: 460 }, "Waypoints", "Коньков Дмитрий", "Руководитель проекта · продукт, архитектура, ИИ", "Постановка задач и приёмка. Детерминированное ядро, граф полномочий, модель угроз"],
      ["elena.jpg", { x: 72, y: 56, side: 460 }, "Gauge", "Конькова Елена", "Системный инженер · аналитика и качество", "Методика оценки, корпус и разметка, проверка сборок и документов, протокол пилота"],
    ];
    const colW = 3.0, d = 2.1;
    for (const [i, [img, box, ic, name, role, desc]] of people.entries()) {
      const cx = L + colW / 2 + i * colW, cy = TOP + 0.1 + d / 2;
      s.addImage({ data: await squarePhoto(path.join(ASSETS, img), box), x: cx - d / 2, y: cy - d / 2, w: d, h: d, rounding: true, altText: `Фото: ${name}` });
      const bd = 0.52, bx = cx + d * 0.36 - bd / 2, by = cy + d * 0.36 - bd / 2;
      s.addShape(pres.shapes.OVAL, { x: bx - 0.05, y: by - 0.05, w: bd + 0.1, h: bd + 0.1, fill: { color: "FFFFFF" }, line: { type: "none" }, objectName: "Обводка значка" });
      ctx.dot(s, bx, by, bd, HEX.accent1, ic);
      const ty = cy + d / 2 + 0.22;
      T(s, name, cx - colW / 2 + 0.05, ty, colW - 0.1, 0.38, { size: 17, bold: true, color: C.text2, align: "center" });
      T(s, role, cx - colW / 2 + 0.05, ty + 0.4, colW - 0.1, 0.5, { size: 11.5, bold: true, color: C.accent1, align: "center" });
      T(s, desc, cx - colW / 2 + 0.12, ty + 0.92, colW - 0.24, 0.9, { size: 11, color: C.text1, align: "center" });
    }
    const x2 = L + 2 * colW + 0.3, w2 = R - x2;
    numTable(s, ["Год", "Кого нанимаем", "Команда"], HIRES, x2, TOP, w2, [0.85, w2 - 1.95, 1.1], { size: 11.5, rowH: 0.42, headH: 0.4, align: ["left", "left", "right"] });
    const yc = TOP + 0.4 + HIRES.length * 0.42 + GAP;
    card(s, x2, yc, w2, BOTTOM - yc, { fill: TINT.blue, line: TINT.blueLine, shadow: false });
    T(s, "Если кто-то уйдёт", x2 + 0.25, yc + 0.16, w2 - 0.5, 0.32, { size: 13, bold: true, color: C.text2, valign: "middle" });
    const releases = (CHANGELOG.match(/^## \d+\.\d+\.\d+ — /gm) || []).length;
    T(s, [
      { text: "Код открыт под MIT, у каждого правила норма и тест, решения описаны в документации — проект передаётся без потерь. Внешних инвесторов нет: ищем банк-партнёра", options: { breakLine: true } },
      { text: `Темп: ${releases} ${plural(releases, "версия", "версии", "версий")} с ${FIRST}; подписанные релизы на GitHub — с 0.4.0, последний — ${N.version} от ${LAST}`, options: { bold: true, color: HEX.accent1 } },
    ], x2 + 0.25, yc + 0.54, w2 - 0.5, BOTTOM - yc - 0.62, { size: 12, color: C.text1, psa: 8 });
    s.addNotes(`[5:10–5:25] Команда. Я отвечаю за продукт, архитектуру и правила, Елена — за методику измерения и качество. Нанимаем под договоры: в ${Y0} году разработчика и юриста-аналитика, к ${YN}-му команда вырастет до ${S.hc[4]} человек.`);
  }

  // ---------- 18. Инвестиции и почему Точка ----------
  {
    const s = slide("Контент", "Питч", "ИНВЕСТИЦИИ И ПОЧЕМУ ТОЧКА", `Просим ${one(FUND)} млн ₽ двумя траншами и пилот; Точке — меньше ручных проверок и защита клиентов от захвата`,
      `Модель, базовый сценарий: транш 1 — накопленный поток ${Y0}–${YEARS[1]} с запасом ${Math.round(BUFFER * 100)}%, транш 2 — остаток до ${YN} года; сделки Точки — ComNews, 2023–2026`);
    const c1 = 3.7, c2 = 3.75, c3 = W - c1 - c2 - 2 * GAP, h = BOTTOM - TOP;
    darkCard(s, L, TOP, c1, h);
    T(s, "ИНВЕСТИЦИИ", L + 0.28, TOP + 0.22, c1 - 0.56, 0.28, { size: 10.5, bold: true, color: HEX.accent2, cs: 1.2, valign: "middle" });
    T(s, `${one(FUND)} млн ₽`, L + 0.28, TOP + 0.55, c1 - 0.56, 0.6, { size: 30, bold: true, color: C.background1, valign: "middle" });
    T(s, `на ${Y0}–${YN} годы по базовому сценарию модели, с запасом ${Math.round(BUFFER * 100)}%`, L + 0.28, TOP + 1.16, c1 - 0.56, 0.5, { size: 11, color: TINT.ice });
    [
      [`Транш 1 · ${one(TR1)} млн ₽`, `${Y0}–${YEARS[1]}. Метрики: решение по пилоту (G2), эксплуатация в банке (G3), второй банк в переговорах (G4)`],
      [`Транш 2 · ${one(TR2)} млн ₽`, `${YEARS[2]}–${YN}. Метрики: ${banks(S.banks[4])} с договором, EBITDA в плюс в ${K.year_ebitda} году`],
    ].forEach(([v, text], i) => {
      const y = TOP + 1.72 + i * 1.12;
      divider(s, L + 0.28, y, c1 - 0.56, "2E4F9E");
      T(s, v, L + 0.28, y + 0.1, c1 - 0.56, 0.32, { size: 14, bold: true, color: HEX.accent2, valign: "middle" });
      T(s, text, L + 0.28, y + 0.44, c1 - 0.56, 0.64, { size: 11, color: TINT.ice });
    });
    // Формат: деньги под ворота или путь EcomCom и Kleek — решаем вместе после пилота.
    const fy = TOP + 1.72 + 2 * 1.12;
    divider(s, L + 0.28, fy, c1 - 0.56, "2E4F9E");
    T(s, "Формат", L + 0.28, fy + 0.1, c1 - 0.56, 0.32, { size: 14, bold: true, color: HEX.accent2, valign: "middle" });
    T(s, "Инвестиции под ворота или вхождение в периметр Точки — решаем после пилота", L + 0.28, fy + 0.44, c1 - 0.56, h - (fy - TOP) - 0.52, { size: 11, color: TINT.ice });
    // На что пойдут деньги первого транша: доли статей в расходах двух первых лет.
    const x2 = L + c1 + GAP;
    card(s, x2, TOP, c2, h);
    T(s, "На что пойдут деньги транша 1", x2 + 0.25, TOP + 0.16, c2 - 0.5, 0.32, { size: 13, bold: true, color: C.text2, valign: "middle" });
    const bmax = c2 - 0.5 - 0.7, rh = 0.6;
    USE.forEach(([name, v], i) => {
      const y = TOP + 0.62 + i * rh, share = v / OPEX2;
      T(s, name, x2 + 0.25, y, c2 - 0.5, 0.26, { size: 10.5, color: C.text1, valign: "middle" });
      s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: x2 + 0.25, y: y + 0.29, w: Math.max(0.08, bmax * share / USE[0][1] * OPEX2), h: 0.18, rectRadius: 0.09, fill: { color: i === 0 ? HEX.accent1 : "9DB8E8" }, line: { type: "none" }, objectName: `Доля расходов: ${name}` });
      T(s, pct(share, 0), x2 + c2 - 0.9, y + 0.22, 0.65, 0.3, { size: 11, bold: true, color: HEX.dk2, align: "right", valign: "middle" });
    });
    const ny = TOP + 0.62 + USE.length * rh + 0.1;
    divider(s, x2 + 0.25, ny, c2 - 0.5);
    T(s, `Расходы ${Y0}–${YEARS[1]} — ${one(OPEX2)} млн ₽, из них ${one(REV2)} млн ₽ покроет выручка; найм — под подписанные договоры`, x2 + 0.25, ny + 0.08, c2 - 0.5, h - (ny - TOP) - 0.16, { size: 10.5, color: TINT.text2 });
    // Почему Точка: что получает каждая сторона.
    const x3 = x2 + c2 + GAP;
    card(s, x3, TOP, c3, h, { fill: TINT.blue, line: TINT.blueLine, shadow: false });
    const ad = 1.05;
    s.addImage({ path: POSE("anna-handshake-full"), x: x3 + c3 - ad - 0.15, y: TOP + 0.12, w: ad, h: ad, altText: "Анна, амбассадор «Мандата», протягивает руку для рукопожатия", objectName: "Фото амбассадора" });
    T(s, "Почему Точка", x3 + 0.25, TOP + 0.2, c3 - ad - 0.5, 0.36, { size: 14, bold: true, color: C.text2, valign: "middle" });
    T(s, "Растит сервисы для клиентов вместе с командами стартапов: EcomCom пришёл с её Pitch Day, Kleek и MPStats сохранили основателей", x3 + 0.25, TOP + 0.56, c3 - ad - 0.45, 0.7, { size: 10, color: TINT.text2 });
    const part = (y, head, items) => {
      T(s, head, x3 + 0.25, y, c3 - 0.5, 0.28, { size: 11, bold: true, color: C.accent1, cs: 1, valign: "middle" });
      bullets(s, items, x3 + 0.25, y + 0.32, c3 - 0.45, 1.6, { size: 10.5, psa: 4 });
    };
    part(TOP + 1.4, "ТОЧКЕ", [
      "проверка представителей компаний при онбординге и в интернет-банке — с нормой и журналом",
      "смена директора видна до платежа: защита клиентов от захвата",
      "готовность к единой форме МЧД с 01.09.2027",
    ]);
    part(TOP + 3.1, "«МАНДАТУ»", [
      "первый банк с большим потоком представителей компаний",
      "пилот на реальных обезличенных пакетах",
      "путь к клиентам Точки: «Мои полномочия» и проверка подписанта контрагента",
    ]);
    s.addNotes(`[5:25–5:50] Инвестиции. Просим около ${r0(FUND)} миллионов двумя траншами: около ${r0(TR1)} на пилот, первый договор и эксплуатацию в ${Y0}–${YEARS[1]} годах, около ${r0(TR2)} — на рост до ${banks(S.banks[4])}. ${pct(USE[0][1] / OPEX2, 0)} расходов — команда. Точке это даёт проверку представителей компаний с доказательством и защиту клиентов от захвата, нам — первый банк и путь к малому бизнесу. Точка уже растит продукты с командами стартапов, как с EcomCom, — мы открыты и к такому пути.`);
  }

  // ---------- 19. Контакты ----------
  {
    const s = pres.addSlide({ masterName: "Заключение", sectionTitle: "Питч" });
    s.addImage({ data: ANNA.final.data, x: ANNA.final.x, y: 0, w: ANNA.final.w, h: ANNA.final.h, altText: "Анна, амбассадор «Мандата», машет рукой на прощание", objectName: "Фото амбассадора" });
    s.addImage({ data: G.lockupDark, x: L, y: 0.66, w: 2.4, h: 0.48, altText: "Логотип «Мандата»", objectName: "Логотип" });
    s.addText(typo("Спасибо! Предлагаем начать с пилота в Точке"), { placeholder: "title" });
    [
      ["Mail", "Коньков Дмитрий, руководитель проекта", "konkov-dmitrij@yandex.ru"],
      ["Mail", "Конькова Елена, аналитика и качество", "konkovaelena@yandex.ru"],
      ["Github", "Код, документы и сайт", "github.com/KonkovDV/Mandat · konkovdv.github.io/Mandat"],
    ].forEach(([ic, who, t], i) => {
      const y = 3.0 + i * 0.72;
      tile(s, L, y + 0.06, 0.46, ic, { fill: TINT.navyTile, icon: "light" });
      T(s, who, L + 0.65, y, 5.75, 0.3, { size: 14, bold: true, color: C.background1, valign: "middle" });
      T(s, t, L + 0.65, y + 0.3, 5.75, 0.3, { size: 13, color: TINT.ice, valign: "middle" });
    });
    s.addShape(pres.shapes.ROUNDED_RECTANGLE, { x: L, y: 5.35, w: 6.25, h: 0.95, rectRadius: 0.12, fill: { color: "FFFFFF", transparency: 90 }, line: { color: HEX.accent2, width: 1.5 }, objectName: "Плашка просьбы" });
    T(s, "Следующий шаг — встреча с владельцем процесса для компаний в Точке, чтобы в январе 2027 года согласовать протокол пилота", L + 0.3, 5.35, 5.65, 0.95, { size: 13.5, bold: true, color: C.background1, valign: "middle" });
    const qw = 1.5, qx = 7.1;
    [[G.qrSite, "Сайт: демо в браузере", "QR-код: konkovdv.github.io/Mandat"], [G.qr, "Код и документы", "QR-код: github.com/KonkovDV/Mandat"]].forEach(([img, label, alt], i) => {
      const qy = 2.95 + i * 2.02;
      card(s, qx, qy, qw, 1.9, { fill: "FFFFFF", line: null, r: 0.14, name: "Карточка QR-кода" });
      s.addImage({ data: img, x: qx + 0.15, y: qy + 0.12, w: qw - 0.3, h: qw - 0.3, altText: alt });
      T(s, label, qx + 0.06, qy + 1.36, qw - 0.12, 0.46, { size: 9.5, bold: true, color: C.text2, align: "center", valign: "middle" });
    });
    s.addNotes("[5:50–6:00] Спасибо. Предлагаем начать с пилота в Точке. Первый QR-код ведёт на сайт с демо, второй — на код. Готовы к вопросам.");
  }
  const PITCH = pages();

  // =====================================================================
  pres.addSection({ title: "Приложение" });
  {
    const s = slide("Контент", "Приложение", "ПРИЛОЖЕНИЕ · ВОПРОСЫ", "Неудобные вопросы инвестора и прямые ответы",
      "Затраты «купить или сделать» и NPV — финансовая модель; данные — docs/DATA_PROTECTION.md; реестры — LIMITS.md; пилот — docs/PILOT.md");
    table(s, ["Вопрос", "Ответ"], [
      ["Почему банк не сделает это сам?", `Может, но дороже: ≈${one(BANK.build_annual[1])} млн ₽ в год против ≈${one(BANK.buy_annual[1])} млн ₽ в год при покупке, и правила придётся сопровождать при каждой смене норм. У нас готовы правила, корпус и протокол пилота`],
      ["Что если ФНС или крупный вендор сделает такой сервис?", "Реестр отвечает про статус доверенности; решение о полномочии на операцию банк принимает сам. Данные реестра и сервисов для «Мандата» — источники, а не замена"],
      ["NPV отрицательный во всех сценариях — зачем вкладываться?", `Модель строгая: ставка ${pct(K.discount, 0)}, первый договор — только после пилота. Результат решают банки уровня 1: на листе «Пять банков уровня 1» с первым и ещё ${banks(UP.banks_t1_other)} к ${YN} году NPV +${one(UP.npv_tv)} млн ₽, IRR ${pct(UP.irr, 0)}`],
      ["Двое — потянете внедрение в банке?", `Найм под договоры: ${S.hc[0]} человека в ${Y0} году, ${S.hc[4]} — в ${YN}-м. Код открыт, у каждого правила норма и тест — знания не завязаны на людей`],
      ["Кто отвечает за решение?", "Банк. «Мандат» даёт основание — норму и поле документа — и журнал; правила вводит в силу подпись юриста банка, спорное решает сотрудник"],
      ["Что с данными клиентов?", `Ядро рассчитано на контур банка и не ходит во внешнюю сеть, отчёты зашифрованы; ${READY.ok} из ${READY.all} пунктов чек-листа защиты данных закрыты тестами, остальные — на стороне банка`],
      ["Насколько свежие данные ЕГРЮЛ и реестра МЧД?", "Их даёт банк: реестр ФНС — через СМЭВ или сервис банка, ЕГРЮЛ — выписка с моментом запроса. Снимок «действует» старше суток — «не проверено» (R-REG-001), реестр молчит — «недостаточно данных»"],
      ["Что если пилот не удастся?", "Стоп-критерий: первое ложное «подтверждено» останавливает пилот. Решение G2 — по замеру: продолжать или остановить"],
      ["Код открыт под MIT — за что платить?", "За сопровождение пакета правил при смене норм, корпус и замеры, внедрение и ответственность команды. Открытый код — аудит для ИБ банка и гарантия, что ядро не исчезнет вместе с поставщиком"],
      ["Готовы войти в периметр Точки, как EcomCom или Kleek?", "Готовы обсуждать после пилота. Тогда в фокусе онбординг Точки и сервисы для её клиентов: «Мои полномочия» и проверка подписанта контрагента; продажи другим банкам — по решению Точки"],
    ], L, TOP - 0.25, W, [3.7, W - 3.7], { size: 10.5, headH: 0.38, rowH: 0.47 });
  }

  return { pitch: PITCH, total: pages() };
};
