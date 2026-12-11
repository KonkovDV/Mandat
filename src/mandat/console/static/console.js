// Консоль стенда «Мандата». Без библиотек и без встроенных скриптов: CSP страницы разрешает только этот файл.
// Данные из ответов выводятся через textContent, разметку из ответа страница не вставляет.
"use strict";
(function () {
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const STATIC = "/console/static/";
  const NUM = new Intl.NumberFormat("ru-RU");

  // Вердикт → цвет, кадр Анны, слово для заголовка и что оно значит для сотрудника.
  const VERDICT = {
    confirmed: { cls: "ok", face: "ok", word: "Подтверждено", mean: "Документы подтверждают полномочие на эту операцию." },
    refuted: { cls: "no", face: "stop", word: "Опровергнуто", mean: "Документы исключают полномочие на эту операцию." },
    needs_review: { cls: "review", face: "think", word: "На разбор", mean: "Решает юрист: кейс встал в его очередь со сроком." },
    insufficient_data: { cls: "gap", face: "docs", word: "Недостаточно данных", mean: "Источник не ответил или документа нет: банк запрашивает недостающее, а не говорит «да»." },
  };
  // Статус проверки → цвет, значок, слово и порядок: сначала то, что требует внимания.
  const CHECK = {
    fail: ["no", "✕", "не пройдено", 0],
    refuted: ["no", "✕", "не пройдено", 0],
    review: ["review", "!", "на разбор", 1],
    not_verified: ["gap", "?", "нет данных", 2],
    missing: ["gap", "?", "нет данных", 2],
    waived: ["info", "•", "подключает пилот", 3],
    ok: ["ok", "✓", "выполнено", 4],
    info_only: ["gap", "i", "только справка", 4],
    not_applicable: ["gap", "–", "не применяется", 5],
  };
  // Что проверяет каждая группа: подсказка при наведении.
  const CHECK_HINT = {
    format: "МЧД читается и разбирается по формату ФНС.",
    identity: "Доверитель, представитель и заявитель в документах совпадают с данными кейса.",
    registry: "МЧД не отменена по данным реестра. На стенде статус приходит из кейса, реестр ФНС подключает пилот.",
    term: "МЧД действует на дату операции.",
    eio: "Доверенность выдал руководитель, записанный в ЕГРЮЛ на дату выдачи.",
    coverage: "Полномочия в МЧД покрывают именно эту операцию.",
    subdelegation: "Передоверие разрешено основной МЧД и действует вся цепочка.",
    charter: "Ограничения устава: порог суммы, совместная подпись, одобрение крупной сделки.",
    text: "Полномочия, записанные текстом, машина не толкует — их читает сотрудник.",
    signature: "Электронную подпись МЧД проверяет сертифицированное СКЗИ банка — подключается в пилоте.",
    bankruptcy: "Сведения о банкротстве из ЕФРСБ — подключаются в пилоте; на стенде приходят из кейса.",
  };
  const EFFECT = {
    refutes: ["no", "опровергает"],
    needs_review: ["review", "на разбор"],
    not_verified: ["gap", "не проверено"],
    supports: ["ok", "подтверждает"],
    info: ["info", "справка"],
  };
  const REVIEW_STATE = {
    queued: ["review", "в очереди"],
    in_review: ["info", "у юриста"],
    docs_requested: ["gap", "ждём документы"],
    accepted: ["ok", "подтверждено юристом"],
    rejected: ["no", "отказ юриста"],
    closed: ["gap", "закрыт"],
    auto_decided: ["ok", "решено автоматически"],
  };
  const REVIEW_ACTION = {
    create: "кейс поставлен в очередь",
    open: "юрист взял кейс",
    accept: "полномочие подтверждено",
    reject: "отказ",
    request_docs: "запрошены документы",
    close: "кейс закрыт",
    appeal: "жалоба клиента: кейс снова в очереди",
  };
  const REASON = {
    open: "",
    accept: "Решение участников об одобрении сделки получено, ограничение устава выполнено",
    reject: "Полномочие на операцию документами не подтверждено",
    request_docs: "Нужно решение общего собрания участников об одобрении сделки",
    close: "",
    appeal: "Клиент оспаривает решение и прикладывает документы",
  };
  const METHOD = { heuristic: "найдено разбором текста", llm_advisory: "предложено моделью", deterministic: "правило" };
  const ALERT = {
    possible_takeover: "признаки захвата компании",
    eio_changed: "смена руководителя",
    poa_revoked: "отмена МЧД",
  };
  const CHARTER_KIND = {
    approval_threshold: "порог одобрения сделки",
    joint_signature: "совместная подпись",
    large_deal_approval: "одобрение крупной сделки",
    unparsed_restriction: "ограничение без порога",
  };
  // Пояснение простыми словами к возражениям, текст которых написан для юриста, а не для посетителя стенда и операциониста.
  // Ключ — начало текста находки: у одного правила бывают разные находки, пояснение подходит только своей.
  const GLOSS = [
    [/^(Шаблоны не классифицировали устав|Найдены положения)/, "Правила прочитали устав шаблонами, но не могут утверждать, что других ограничений в нём нет. Решение за юристом. В строгом профиле прочитанный юристом устав закрывает заключение из реестра (вкладка «Юрист»)."],
  ];
  function gloss(text) {
    const found = GLOSS.find(([pattern]) => pattern.test(String(text || "")));
    return found ? found[1] : "";
  }
  // Первая строка демо-кейсов: по кейсу на каждый из четырёх ответов.
  const FEATURED = ["14_old_director_charter_cleared", "07_revoked", "09_charter_limit", "08_registry_unavailable"];
  // Короткие названия для карточек, где полное название — описание теста; полное остаётся в подсказке.
  const SHORT_TITLE = {
    "14_old_director_charter_cleared": "Устав размечен, ограничений нет: смена руководителя — только сигнал",
  };

  const state = { session: null, demo: [], operations: [], today: "", upload: { poas: [], egrul: "" }, channel: "rest", decided: [] };

  function el(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }
  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
    return node;
  }
  function tag(kind, text, hint) {
    const node = el("span", "tag " + kind, text);
    if (hint) node.title = hint;
    return node;
  }
  // «НА РАЗБОР» → «На разбор»: подписи вердиктов приходят прописными, на странице — как в предложении.
  function soft(label) {
    const text = String(label || "");
    return text ? text[0].toUpperCase() + text.slice(1).toLowerCase() : "";
  }
  function verdictWord(code, label) {
    return (VERDICT[code] && VERDICT[code].word) || soft(label);
  }
  // Номер демо-кейса для людей: «09_charter_limit» → «№ 09».
  function caseNo(name) {
    const m = /^(\d+)_/.exec(String(name || ""));
    return m ? "№ " + m[1] : String(name || "");
  }
  function shortTitle(c) {
    return SHORT_TITLE[c.name] || c.title;
  }
  function demoTitle(name) {
    const found = state.demo.find((c) => c.name === name);
    return found ? caseNo(name) + " · " + shortTitle(found) : String(name);
  }
  // Название кейса в карточке вердикта: у демо-кейса — короткое, как на кнопке.
  function displayTitle(title) {
    const found = state.demo.find((c) => c.title === title);
    return found ? shortTitle(found) : title;
  }
  function face(kind) {
    const img = el("img", "face");
    img.src = STATIC + "anna-" + kind + "-160.webp";
    img.alt = "";
    img.width = 52;
    img.height = 52;
    img.setAttribute("aria-hidden", "true");
    img.decoding = "async";
    return img;
  }
  // Кадр Анны — только у последнего результата вкладки: у прежних он снимается.
  function markLatest(panel, card, kind) {
    $$(".results .face", panel).forEach((img) => img.remove());
    card.prepend(face(kind));
  }
  function rub(value) {
    return value === null || value === undefined || value === "" ? "—" : NUM.format(value) + " ₽";
  }
  function day(value) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ""));
    return m ? m[3] + "." + m[2] + "." + m[1] : String(value || "—");
  }
  function moment(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value || "") : date.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" });
  }
  function hours(value) {
    return String(value).replace(".", ",") + " ч";
  }
  const SESSION_REPLACED = "Прежняя сессия закончилась — открыта новая, кейсы прежней сессии стёрты со стенда.";
  function notice(text) {
    // Ошибка сразу после смены сессии (например, кейс прежней сессии) не стирает объяснение, почему так вышло.
    if (text !== SESSION_REPLACED && Date.now() - (state.replacedAt || 0) < 3000) text = SESSION_REPLACED + " " + text;
    $("#notice-text").textContent = text;
    $("#notice").hidden = false;
    clearTimeout(notice.timer);
    notice.timer = setTimeout(() => { $("#notice").hidden = true; }, 9000);
  }
  $("#notice-close").addEventListener("click", () => { $("#notice").hidden = true; });
  $("#consult-empty-go").addEventListener("click", () => selectTab("check", true));
  function busy(button, on, label) {
    if (!button) return;
    if (on) {
      button.dataset.label = button.textContent;
      if (label) button.textContent = label;
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
    } else {
      if (button.dataset.label !== undefined && !button.querySelector("b")) button.textContent = button.dataset.label;
      button.disabled = false;
      button.removeAttribute("aria-busy");
    }
  }
  // Таблица, которая на узком экране прокручивается вбок: область доступна с клавиатуры и названа для диктора.
  function scrollBox(label) {
    const box = el("div", "scroll");
    box.tabIndex = 0;
    box.setAttribute("role", "region");
    box.setAttribute("aria-label", label);
    return box;
  }
  // Новый результат — в поле зрения: на телефоне он иначе остаётся ниже формы.
  function reveal(node) {
    if (!node) return;
    const rect = node.getBoundingClientRect();
    if (rect.top >= 0 && rect.top < window.innerHeight * 0.6) return;
    node.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
  }
  function emptyState(title, text, action) {
    const box = el("div", "empty");
    box.append(el("b", "", title), el("p", "", text));
    if (action) box.append(action);
    return box;
  }
  function goButton(label, tab) {
    const button = el("button", "btn small", label);
    button.type = "button";
    button.addEventListener("click", () => selectTab(tab, true));
    return button;
  }

  async function call(method, path, body, retried) {
    const options = { method, credentials: "same-origin", cache: "no-store", headers: {} };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch (e) {
      return { ok: false, status: 0, data: { detail: "сервер стенда не отвечает — проверьте связь и повторите" } };
    }
    let data;
    try {
      data = await response.json();
    } catch (e) {
      data = { detail: "сервер ответил не в формате JSON" };
    }
    if (response.status === 401 && !retried && path !== "/console/api/session") {
      const had = !!state.session;
      await openSession();
      if (had) sessionReplaced();
      return call(method, path, body, true);
    }
    return { ok: response.ok, status: response.status, data };
  }
  // Сессия закончилась (срок или вытеснение): сервер уже стёр её кейсы, страница убирает их следы и говорит об этом.
  function sessionReplaced() {
    ["#check-result", "#check-history", "#consult-result", "#review-queue", "#review-done", "#registry-result", "#dbo-credential", "#dbo-log"].forEach((sel) => clear($(sel)));
    state.decided = [];
    state.dbo = false;
    scenarioButtons([]);
    $("#dbo-hint").textContent = "Сначала выпустите удостоверение — кнопки ниже станут доступны.";
    $$(".case-btn[aria-current]").forEach((b) => b.removeAttribute("aria-current"));
    notice(SESSION_REPLACED);
    state.replacedAt = Date.now();
  }
  function problemText(reply) {
    const detail = reply.data && reply.data.detail;
    if (typeof detail === "string") return detail;
    return "запрос не выполнен (код " + reply.status + ")";
  }

  // --- шапка: сессия и модель с подсказками ----------------------------------------------------------------------
  function popRows(rows) {
    const dl = el("dl");
    rows.forEach(([k, v]) => dl.append(el("dt", "", k), el("dd", "", v)));
    return dl;
  }
  function renderSessionPop(s) {
    const pill = $("#pill-session");
    $(".pill-text", pill).textContent = "Ваша сессия";
    pill.classList.add("on");
    const limits = s.limits || {};
    const life = limits.idle_hours
      ? "Закрывается после " + hours(limits.idle_hours) + " без действий и не позже чем через " + hours(limits.lifetime_hours) + " после открытия. Тогда её кейсы стираются со стенда."
      : "Сессия ограничена по времени: когда она закрывается, её кейсы стираются со стенда.";
    pill.title = "Ваша сессия: кейсы видны только в этом браузере. " + life;
    const body = clear($("#pop-session-body"));
    body.append(
      el("p", "", "Отдельная сессия этого браузера. Проверенные кейсы, очередь юриста и удостоверения ДБО видны только в ней — другие посетители стенда их не видят."),
      el("p", "", life),
      popRows([
        ["Роли", "оператор, юрист и система ДБО — без прав администратора и удаления"],
        ["Кейсов", "до " + (limits.max_cases || 30) + ", новые вытесняют самые старые"],
        ["Номер", s.session],
      ]),
      el("p", "fine", "Реестр заключений на вкладке «Юрист» общий для всего стенда. Не вносите настоящие персональные данные."),
    );
  }
  function renderModelPop(m) {
    const pill = $("#pill-model");
    const paused = !!(m.enabled && m.paused);
    pill.classList.toggle("on", !!m.enabled && !paused);
    pill.classList.toggle("paused", paused);
    $(".pill-text", pill).textContent = m.enabled ? m.label + (paused ? " · пауза" : "") : "Модель не подключена";
    pill.title = m.enabled
      ? m.label + " читает только строки устава о полномочиях и предлагает факты с цитатой. Вердикт выносят правила."
      : "Модель не подключена: пояснение собирается из фактов отчёта.";
    const body = clear($("#pop-model-body"));
    if (!m.enabled) {
      body.append(
        el("p", "", "Модель не подключена: консультант собирает пояснение из фактов отчёта и разбора устава. Вердикт от этого не меняется."),
        el("p", "fine", "Банк подключает свою модель адресом OpenAI-совместимого API — в контуре банка, без внешней сети."),
      );
      return;
    }
    const lead = (label, text) => {
      const p = el("p");
      p.append(el("b", "", label + " "), document.createTextNode(text));
      return p;
    };
    body.append(
      popRows([["Модель", m.label], ["Площадка", m.provider || "—"]]),
      lead("Что делает:", "читает устав и предлагает факты об ограничениях полномочий — например, порог одобрения сделки — с дословной цитатой."),
      lead("Что получает:", "только строки устава о полномочиях, ФИО и реквизиты заменены метками."),
      lead("Чего не делает:", "не выносит вердикт. Каждый её факт проходит шлюз цитаты, а вердикт считают правила — справка его не меняет."),
    );
    if (paused) body.append(el("p", "callout", soft(m.note) + ". Пока пауза, пояснение собирается из фактов отчёта."));
  }
  function setupPopover(pillId, popId) {
    const pill = $(pillId);
    const pop = $(popId);
    pill.addEventListener("click", (event) => {
      event.stopPropagation();
      const open = pop.hidden;
      closePopovers();
      pop.hidden = !open;
      pill.setAttribute("aria-expanded", open ? "true" : "false");
    });
    pop.addEventListener("click", (event) => event.stopPropagation());
  }
  function closePopovers(focusBack) {
    [["#pill-session", "#pop-session"], ["#pill-model", "#pop-model"]].forEach(([p, q]) => {
      if (!$(q).hidden && focusBack) $(p).focus();
      $(q).hidden = true;
      $(p).setAttribute("aria-expanded", "false");
    });
  }
  setupPopover("#pill-session", "#pop-session");
  setupPopover("#pill-model", "#pop-model");
  document.addEventListener("click", () => closePopovers());
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") closePopovers(true); });

  async function openSession() {
    const reply = await call("POST", "/console/api/session", {}, true);
    if (!reply.ok) {
      $(".pill-text", $("#pill-session")).textContent = "Сессия не открыта";
      notice("Сессия консоли не открыта: " + problemText(reply) + ". Обновите страницу через минуту.");
      return;
    }
    state.session = reply.data;
    renderSessionPop(reply.data);
    renderModelPop(reply.data.model);
    const foot = $("#foot-principals");
    foot.textContent = "Стенд на вымышленных данных, профиль demo. У вашей сессии три учётные записи — оператор, юрист и система ДБО — без прав администратора и удаления.";
    if (reply.data.commit) foot.textContent += " Сборка " + reply.data.commit.slice(0, 12) + ".";
    const m = reply.data.model;
    $("#consult-model").disabled = !m.enabled;
    $("#consult-model").checked = m.enabled;
    $("#consult-model-note").textContent = m.enabled
      ? m.label + " (" + (m.provider || "площадка модели") + ") получает только строки устава о полномочиях — с метками вместо ФИО."
      : "Модель не подключена: консультант отвечает по фактам отчёта и разбору устава. Банк подключает свою модель на пилоте.";
    updateCaseSelect(reply.data.cases);
  }
  function updateCaseSelect(cases) {
    if (!state.session) return;
    state.session.cases = cases;
    const select = clear($("#consult-case"));
    $("#consult-go").disabled = !cases.length;
    $("#consult-empty").hidden = !!cases.length;
    if (!cases.length) {
      select.append(el("option", "", "Сначала проверьте кейс на вкладке «Проверка»"));
      select.disabled = true;
      return;
    }
    select.disabled = false;
    cases.forEach((c) => {
      const option = el("option", "", c.title + " · …" + String(c.case_id).slice(-6));
      option.value = c.case_id;
      select.append(option);
    });
  }

  // --- вкладки --------------------------------------------------------------------------------------------------
  const TABS = ["check", "consult", "review", "dbo", "eval", "analytics"];
  function selectTab(name, focus) {
    if (!TABS.includes(name)) name = "check";
    // Новая вкладка открывается с начала, а не с места прокрутки прежней.
    if ($("#" + name).hidden && state.started) window.scrollTo(0, 0);
    TABS.forEach((tab) => {
      const button = $("#tab-" + tab);
      const on = tab === name;
      button.setAttribute("aria-selected", on ? "true" : "false");
      button.tabIndex = on ? 0 : -1;
      $("#" + tab).hidden = !on;
      if (on && focus) button.focus();
      if (on) button.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
    if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
    // Заголовок вкладки браузера называет раздел: в списке вкладок видно, где открыта консоль.
    document.title = $("#tab-" + name).textContent + " — Мандат, консоль стенда";
    if (name === "review") { loadQueue(); loadRegistry(); }
  }
  TABS.forEach((tab, index) => {
    const button = $("#tab-" + tab);
    button.addEventListener("click", () => selectTab(tab));
    button.addEventListener("keydown", (event) => {
      let next = null;
      if (event.key === "ArrowRight") next = (index + 1) % TABS.length;
      if (event.key === "ArrowLeft") next = (index + TABS.length - 1) % TABS.length;
      if (event.key === "Home") next = 0;
      if (event.key === "End") next = TABS.length - 1;
      if (next === null) return;
      event.preventDefault();
      selectTab(TABS[next], true);
    });
  });
  window.addEventListener("hashchange", () => selectTab(location.hash.slice(1)));
  $("#theme").addEventListener("click", () => {
    const root = document.documentElement;
    const dark = root.dataset.theme === "dark" ||
      (!root.dataset.theme && window.matchMedia("(prefers-color-scheme: dark)").matches);
    root.dataset.theme = dark ? "light" : "dark";
    $("#theme").setAttribute("aria-pressed", dark ? "false" : "true");
    try { localStorage.setItem("mandat-theme", root.dataset.theme); } catch (e) { /* выбор не сохраняется */ }
  });
  // Кнопка темы сообщает, включена ли тёмная тема: «нажата» — тёмная.
  $("#theme").setAttribute("aria-pressed", (document.documentElement.dataset.theme === "dark" ||
    (!document.documentElement.dataset.theme && window.matchMedia("(prefers-color-scheme: dark)").matches)) ? "true" : "false");

  // --- «Проверка» -----------------------------------------------------------------------------------------------
  function caseButton(c) {
    const button = el("button", "case-btn");
    button.type = "button";
    button.dataset.name = c.name;
    const v = VERDICT[c.expected] || VERDICT.insufficient_data;
    button.title = c.title + ". Нажмите, чтобы проверить.";
    const foot = el("span", "foot-row");
    foot.append(tag(v.cls, "ожидаем: " + verdictWord(c.expected, c.expected_label).toLowerCase()));
    button.append(el("span", "n", "Кейс " + caseNo(c.name)), el("span", "t", shortTitle(c)), foot);
    button.addEventListener("click", () => runCheck({ demo: c.name }, button));
    return button;
  }
  function renderDemo() {
    const featured = clear($("#demo-featured"));
    const others = clear($("#demo-cases"));
    const fill = clear($("#fill-demo"));
    FEATURED.forEach((name) => {
      const c = state.demo.find((d) => d.name === name);
      if (c) featured.append(caseButton(c));
    });
    state.demo.forEach((c) => {
      if (!FEATURED.includes(c.name)) others.append(caseButton(c));
      const option = el("option", "", caseNo(c.name) + " — " + shortTitle(c));
      option.value = c.name;
      fill.append(option);
    });
    const ops = clear($("#up-op"));
    state.operations.forEach((op) => {
      const option = el("option", "", op.name);
      option.value = op.code;
      ops.append(option);
    });
    $("#up-date").value = state.today;
  }
  async function runCheck(payload, button) {
    if (button) {
      if (button.getAttribute("aria-busy") === "true") return;
      button.setAttribute("aria-busy", "true");
    }
    const reply = await call("POST", "/console/api/check", payload);
    if (button) button.removeAttribute("aria-busy");
    if (!reply.ok) {
      notice("Проверка не выполнена: " + problemText(reply));
      return false;
    }
    $$(".case-btn[aria-current]").forEach((b) => b.removeAttribute("aria-current"));
    if (button) button.setAttribute("aria-current", "true");
    const target = $("#check-result");
    const previous = target.firstElementChild;
    if (previous && previous.dataset.summary) pushHistory(JSON.parse(previous.dataset.summary));
    clear(target);
    renderReport(target, reply.data, $("#check"));
    updateCaseSelect(reply.data.cases);
    target.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "start" });
    // Фокус — на вердикт: экранный диктор читает ответ, а Tab ведёт дальше по карточке, а не с начала страницы.
    const verdictHeading = $(".label-big", target);
    if (verdictHeading) verdictHeading.focus({ preventScroll: true });
    explainLater(target, reply.data.case_id);
    return true;
  }
  // Вторая фаза: пояснение консультанта догружается после карточки вердикта.
  async function explainLater(target, caseId) {
    const card = el("article", "card");
    const model = !!(state.session && state.session.model.enabled);
    card.append(el("h2", "section-title", "Почему так — пояснение консультанта"), el("p", "pending", model
      ? "Собираем пояснение; модель тем временем читает строки устава — это займёт несколько секунд…"
      : "Собираем пояснение из фактов отчёта…"));
    const verdictCard = target.firstElementChild;
    verdictCard.after(card);
    const reply = await call("POST", "/console/api/consult", { case_id: caseId, use_model: model });
    clear(card).append(el("h2", "section-title", "Почему так — пояснение консультанта"));
    if (!reply.ok) {
      card.append(el("p", "note", "Пояснение не получено: " + problemText(reply) + ". Вердикт выше от него не зависит."));
      return;
    }
    const d = reply.data;
    const list = el("ul", "plain");
    d.explanation.forEach((s) => list.append(el("li", "", s.text)));
    card.append(list);
    let source = "Каждая фраза дословно взята из факта отчёта — модель здесь ничего не дописывает.";
    if (d.advice && d.advice.error) source = soft(d.advice.error) + ". Вердикт от этого не меняется.";
    else if (d.advice) source = "Справка модели по уставу" + (d.advice.cached ? " (из кэша)" : "") + ": шлюз принял фактов " + d.advice.accepted.length + " из " + d.advice.proposed + " — " + d.advice_label + ".";
    card.append(el("p", "fine", source));
    const more = el("button", "btn small ghost", "Подробнее: факты, устав и справка модели");
    more.type = "button";
    more.addEventListener("click", () => {
      selectTab("consult", true);
      $("#consult-case").value = caseId;
      renderConsult(d);
    });
    card.append(more);
  }
  function pushHistory(item) {
    const box = $("#check-history");
    if (!box.firstChild) box.append(el("h2", "section-title", "Проверено в этой сессии"));
    const row = el("div", "item");
    row.append(tag((VERDICT[item.verdict] || VERDICT.insufficient_data).cls, verdictWord(item.verdict, item.verdict_label)), el("span", "", displayTitle(item.title)), el("span", "id", "…" + String(item.case_id).slice(-6)));
    if (item.report_url) {
      const link = el("a", "", "Карточка ↗");
      link.href = item.report_url;
      link.target = "_blank";
      link.rel = "noopener";
      link.title = "Карточка для сотрудника по этому кейсу. Откроется в новой вкладке.";
      row.append(link);
    }
    box.firstChild.after(row);
  }
  function checklist(checks) {
    const rows = Object.entries(checks || {}).map(([key, c]) => {
      const [cls, icon, word, order] = CHECK[c.status] || ["gap", "?", c.status, 6];
      return { key, label: c.label, cls, icon, word, order };
    });
    rows.sort((a, b) => a.order - b.order);
    const counts = {};
    rows.forEach((r) => { if (r.cls !== "ok") counts[r.word] = (counts[r.word] || 0) + 1; });
    const done = rows.filter((r) => r.cls === "ok").length;
    const rest = Object.entries(counts).map(([w, n]) => w + " — " + n);
    const head = el("p", "checks-head", "Проверки: выполнено " + done + " из " + rows.length + (rest.length ? " · " + rest.join(" · ") : ""));
    const list = el("ul", "checklist");
    rows.forEach((r) => {
      const li = el("li", r.cls);
      li.title = r.label + ": " + r.word + ". " + (CHECK_HINT[r.key] || "");
      li.append(el("span", "ico", r.icon), el("span", "name", r.label), el("span", "st", r.word));
      list.append(li);
    });
    return [head, list];
  }
  function renderReport(target, d, panel) {
    const v = VERDICT[d.verdict] || VERDICT.insufficient_data;
    const card = el("article", "card verdict " + v.cls);
    card.dataset.summary = JSON.stringify({ verdict: d.verdict, verdict_label: d.verdict_label, title: d.title, case_id: d.case_id, report_url: d.report_url });
    const body = el("div", "body");
    const heading = el("h2", "label-big", verdictWord(d.verdict, d.verdict_label));
    heading.tabIndex = -1;
    body.append(el("p", "case-title", displayTitle(d.title) || "Кейс"), heading, el("p", "verdict-mean", v.mean));
    if (d.objection_text) {
      const reason = el("div", "reason");
      const label = el("span", "reason-label", d.objection_label || "Главная причина");
      reason.append(label, el("p", "", d.objection_text));
      if (gloss(d.objection_text)) reason.append(el("span", "gloss", gloss(d.objection_text)));
      if (d.objection_rule) reason.append(el("span", "fine", "Правило " + d.objection_rule));
      body.append(reason);
    }
    const op = d.operation || {};
    const facts = el("dl", "facts");
    [
      ["Организация", (d.organization && d.organization.name) || "—"],
      ["Операция", op.name || op.code || "—"],
      ["Сумма", rub(op.amount_rub)],
      ["Дата операции", day(op.date)],
    ].forEach(([k, val], i) => {
      const cell = el("div", i < 2 ? "wide" : "");
      cell.append(el("dt", "", k), el("dd", "", val));
      facts.append(cell);
    });
    body.append(facts);
    body.append(...checklist(d.checks));
    const actions = el("div", "actions");
    const toReview = d.verdict === "needs_review" || d.verdict === "insufficient_data";
    if (toReview) {
      const queue = el("button", "btn primary small", "Открыть очередь юриста");
      queue.type = "button";
      queue.addEventListener("click", () => selectTab("review", true));
      actions.append(queue);
    }
    const link = el("a", "btn small" + (toReview ? "" : " primary"), "Карточка для сотрудника ↗");
    link.href = d.report_url;
    link.target = "_blank";
    link.rel = "noopener";
    link.title = "Одна страница для операциониста: вердикт, причины, шаги и доказательства. Откроется в новой вкладке.";
    actions.append(link);
    const meta = el("span", "fine", "кейс …" + String(d.case_id).slice(-6) + (d.elapsed_ms !== undefined ? " · ответ API за " + NUM.format(d.elapsed_ms) + " мс" : ""));
    meta.title = "Номер кейса " + d.case_id;
    actions.append(meta);
    body.append(actions);
    card.append(body);
    target.append(card);
    markLatest(panel, card, v.face);
    if ((d.next_steps || []).length) {
      const steps = el("article", "card");
      steps.append(el("h2", "section-title", "Что сделать дальше"));
      const list = el("ul", "steps-list");
      d.next_steps.forEach((s) => {
        const li = el("li");
        li.append(el("span", "", s.action));
        if (s.unit) li.append(tag("gap", s.unit, "Кто делает этот шаг"));
        list.append(li);
      });
      steps.append(list);
      target.append(steps);
    }
    target.append(evidenceCard(d.evidence || []));
    const chain = el("article", "card");
    chain.append(el("h2", "section-title", "Цепочка полномочий"), el("p", "sub", "От руководителя по ЕГРЮЛ к представителю: каждое звено — документ."));
    const links = el("ul", "plain");
    (d.chain || []).forEach((line) => links.append(el("li", "", line)));
    if (!(d.chain || []).length) links.append(el("li", "", "Доверенности нет: полномочие — у руководителя по ЕГРЮЛ."));
    chain.append(links);
    if ((d.stand || []).length) {
      const pilot = el("details");
      pilot.append(el("summary", "", "Граница стенда: что подключает пилот"));
      const list = el("ul", "plain");
      d.stand.forEach((line) => list.append(el("li", "", line)));
      pilot.append(list);
      chain.append(pilot);
    }
    target.append(chain);
  }
  function findingNode(f) {
    const node = el("div", "finding");
    const head = el("div", "head");
    const [cls, word] = EFFECT[f.effect] || ["gap", f.effect];
    head.append(tag(cls, word), el("span", "check-name", f.check), el("span", "rule", f.rule_id));
    node.append(head, el("p", "msg", f.message));
    const dl = el("dl", "src");
    (f.sources || []).forEach((s) => {
      const dd = el("dd");
      if (s.quote) dd.append(el("span", "", "«" + s.quote + "»"));
      if (s.locator && s.locator !== "text") dd.append(el("span", "loc", s.locator));
      if (!s.quote && (!s.locator || s.locator === "text")) dd.append(el("span", "", "документ целиком"));
      dl.append(el("dt", "", s.source), dd);
    });
    if (f.norm_ref) dl.append(el("dt", "", "Норма"), el("dd", "", f.norm_ref));
    if (dl.childNodes.length) node.append(dl);
    return node;
  }
  function evidenceCard(rows) {
    const card = el("article", "card evidence");
    card.append(el("h2", "section-title", "Доказательства"), el("p", "sub", "У каждой находки — источник: поле МЧД, запись ЕГРЮЛ, фраза устава — и норма закона."));
    const deciding = rows.filter((r) => r.effect !== "supports" && r.effect !== "info");
    const supporting = rows.filter((r) => r.effect === "supports");
    const first = deciding.concat(supporting).slice(0, Math.max(4, deciding.length));
    first.forEach((r) => card.append(findingNode(r)));
    const rest = rows.filter((r) => !first.includes(r));
    if (rest.length) {
      const more = el("details");
      more.append(el("summary", "", "Остальные находки: " + rest.length));
      rest.forEach((r) => more.append(findingNode(r)));
      card.append(more);
    }
    return card;
  }
  $("#mode-demo").addEventListener("click", () => switchMode(false));
  $("#mode-upload").addEventListener("click", () => switchMode(true));
  function switchMode(upload) {
    $("#mode-demo").setAttribute("aria-pressed", upload ? "false" : "true");
    $("#mode-upload").setAttribute("aria-pressed", upload ? "true" : "false");
    $("#demo-pane").hidden = upload;
    $("#upload-pane").hidden = !upload;
  }
  $("#up-poa").addEventListener("change", async (event) => {
    const files = Array.from(event.target.files || []).slice(0, 3);
    state.upload.poas = await Promise.all(files.map((f) => f.text()));
    $("#up-poa-note").textContent = files.length ? "Выбрано: " + files.map((f) => f.name).join(", ") : "До трёх файлов: основная МЧД и передоверие.";
  });
  $("#up-egrul").addEventListener("change", async (event) => {
    const file = (event.target.files || [])[0];
    state.upload.egrul = file ? await file.text() : "";
    $("#up-egrul-note").textContent = file ? "Выбрано: " + file.name : "Из неё берутся организация и руководитель.";
  });
  $("#up-charter-file").addEventListener("change", async (event) => {
    const file = (event.target.files || [])[0];
    if (file) $("#up-charter").value = await file.text();
  });
  $("#fill-go").addEventListener("click", async () => {
    const name = $("#fill-demo").value;
    const button = $("#fill-go");
    busy(button, true, "Подставляем…");
    const reply = await call("GET", "/console/api/cases/" + encodeURIComponent(name));
    busy(button, false);
    if (!reply.ok) {
      notice("Документы не подставлены: " + problemText(reply));
      return;
    }
    const d = reply.data;
    state.upload.poas = d.poas;
    state.upload.egrul = d.egrul;
    $("#up-poa-note").textContent = "Из демо-кейса " + caseNo(name) + ": МЧД — " + d.poas.length;
    $("#up-egrul-note").textContent = "Из демо-кейса " + caseNo(name);
    $("#up-charter").value = d.charter || "";
    $("#up-op").value = d.operation.code;
    $("#up-amount").value = d.operation.amount_rub || "";
    $("#up-date").value = d.operation.date || state.today;
    $("#up-name").value = d.requester.full_name || "";
    $("#up-inn").value = d.requester.inn || "";
    $("#up-snils").value = d.requester.snils || "";
    $("#up-registry").value = d.registry_status;
    $("#up-status").textContent = "Документы демо-кейса " + caseNo(name) + " подставлены. Измените поле и нажмите «Проверить документы».";
  });
  // Проверка формы до отправки: человеческие слова вместо имён полей API.
  function uploadProblem() {
    if (!state.upload.poas.length) return "добавьте файл МЧД или подставьте документы демо-кейса";
    if (!state.upload.egrul) return "добавьте выписку ЕГРЮЛ в JSON";
    if (!$("#up-name").value.trim()) return "укажите ФИО заявителя";
    if (!/^\d{10}(\d{2})?$/.test($("#up-inn").value.trim())) return "ИНН заявителя — 10 или 12 цифр";
    if (!$("#up-date").value) return "укажите дату операции";
    return "";
  }
  $("#upload-pane").addEventListener("submit", async (event) => {
    event.preventDefault();
    const problem = uploadProblem();
    $("#up-inn").setAttribute("aria-invalid", problem.startsWith("ИНН") ? "true" : "false");
    if (problem) {
      $("#up-status").textContent = "";
      notice("Проверка не запущена: " + problem + ".");
      return;
    }
    const amount = parseInt($("#up-amount").value, 10);
    const payload = {
      upload: {
        poas: state.upload.poas,
        egrul: state.upload.egrul,
        charter: $("#up-charter").value,
        operation: { code: $("#up-op").value, date: $("#up-date").value, amount_rub: Number.isFinite(amount) ? amount : null },
        requester: { full_name: $("#up-name").value.trim(), inn: $("#up-inn").value.trim(), snils: $("#up-snils").value.trim() },
        registry_status: $("#up-registry").value,
      },
    };
    const button = $("#up-go");
    busy(button, true, "Проверяем…");
    const done = await runCheck(payload);
    busy(button, false);
    $("#up-status").textContent = done ? "Готово: ответ ниже." : "";
  });

  // --- «Консультант» --------------------------------------------------------------------------------------------
  $("#consult-go").addEventListener("click", async () => {
    const caseId = $("#consult-case").value;
    if (!caseId || $("#consult-case").disabled) {
      notice("Сначала проверьте кейс на вкладке «Проверка» — консультант объясняет уже вынесенный вердикт.");
      return;
    }
    const button = $("#consult-go");
    busy(button, true, "Консультант читает…");
    const reply = await call("POST", "/console/api/consult", { case_id: caseId, use_model: $("#consult-model").checked });
    busy(button, false);
    button.disabled = $("#consult-case").disabled;
    if (!reply.ok) {
      notice("Консультант не ответил: " + problemText(reply));
      return;
    }
    renderConsult(reply.data);
    reveal($("#consult-result"));
  });
  function factRef(id, index, facts) {
    let label = "факт " + (index[id] || "?");
    if (id === "verdict") label = "вердикт";
    else if (id.startsWith("step:")) label = "шаг " + id.slice(5);
    const node = el("span", "ref", label);
    const fact = facts.find((f) => f.id === id);
    node.title = fact ? fact.text : "Ссылка на факт отчёта";
    return node;
  }
  function renderConsult(d) {
    const target = clear($("#consult-result"));
    const head = el("article", "card");
    const chips = el("div", "chips");
    const verdictCode = Object.keys(VERDICT).find((k) => soft(d.verdict_label) === VERDICT[k].word);
    chips.append(tag((VERDICT[verdictCode] || VERDICT.insufficient_data).cls, "Вердикт правил: " + soft(d.verdict_label).toLowerCase()), tag("gap", "кейс …" + String(d.case_id).slice(-6), "Номер кейса " + d.case_id));
    const paused = d.model.paused ? " Сейчас: " + d.model.note + "." : "";
    head.append(chips, el("p", "note", d.model.enabled
      ? d.model.label + " подключена: её ответ — " + d.advice_label + "." + paused
      : "Модель не подключена: ответ собран из фактов отчёта и разбора устава. На пилоте банк подключает свою модель адресом OpenAI-совместимого API."));
    target.append(head);

    const explain = el("article", "card");
    explain.append(el("h2", "section-title", d.question));
    const index = {};
    d.facts.filter((f) => f.id !== "verdict" && !f.id.startsWith("step:")).forEach((f, i) => { index[f.id] = i + 1; });
    const list = el("ul", "plain");
    d.explanation.forEach((s) => {
      const li = el("li", "", s.text);
      s.fact_ids.forEach((id) => li.append(factRef(id, index, d.facts)));
      list.append(li);
    });
    explain.append(list);
    explain.append(el("p", "fine", "Каждая фраза ссылается на факт отчёта — наведите на метку, чтобы увидеть его. Фраз отброшено шлюзом: " + d.explanation_dropped + "."));
    const facts = el("details");
    facts.append(el("summary", "", "Все факты отчёта: " + d.facts.length));
    const factList = el("ul", "plain");
    d.facts.forEach((f) => {
      const li = el("li", "", f.text);
      li.prepend(factRef(f.id, index, d.facts), document.createTextNode(" "));
      factList.append(li);
    });
    facts.append(factList);
    explain.append(facts);
    target.append(explain);

    const charter = el("article", "card");
    charter.append(el("h2", "section-title", "Устав: что нашёл разбор текста"));
    if (!d.charter.present) {
      charter.append(el("p", "note", "Устава в кейсе нет: ограничения полномочий руководителя юрист проверит по запросу документов."));
    } else if (!d.charter.facts.length) {
      charter.append(el("p", "note", "Шаблоны ограничений в тексте не нашли. Это не доказывает, что ограничений нет: кейс с уставом без заключения юриста автоматически не подтверждается."));
    } else {
      d.charter.facts.forEach((f) => charter.append(charterFact(f)));
    }
    target.append(charter);

    if (d.advice) target.append(adviceCard(d.advice));
  }
  function charterFact(f) {
    const node = el("div", "finding");
    const head = el("div", "head");
    head.append(tag("info", CHARTER_KIND[f.kind] || f.kind));
    if (f.value) head.append(el("span", "check-name", rub(Number(f.value))));
    const how = el("span", "fine", "уверенность " + String(f.confidence).replace(".", ",") + " · " + (METHOD[f.method] || f.method));
    how.title = "Уверенность от 0 до 1. При низкой уверенности шлюз отдаёт кейс человеку.";
    head.append(how);
    const where = /^text:(\d+)-(\d+)$/.exec(String(f.locator || ""));
    node.append(head, el("p", "", "«" + f.quote + "»"), el("span", "fine", where ? "Знаки " + where[1] + "–" + where[2] + " текста устава" : f.locator));
    return node;
  }
  function adviceCard(a) {
    const card = el("article", "card");
    const head = el("div", "chips");
    head.append(tag("review", a.label));
    card.append(el("h2", "section-title", "Справка модели по уставу"), head);
    if (a.sent) {
      const sent = el("details");
      sent.append(el("summary", "", "Что ушло в модель: только строки о полномочиях, ФИО и реквизиты — метками"));
      sent.append(el("pre", "", a.sent));
      card.append(sent);
    }
    if (a.error) {
      card.append(el("p", "note", soft(a.error) + ". Вердикт и пояснение выше от модели не зависят."));
      return card;
    }
    card.append(el("p", "", "Модель предложила фактов: " + a.proposed + ", шлюз принял: " + a.accepted.length + "."));
    a.accepted.forEach((f) => card.append(charterFact(f)));
    if (a.dropped.length) {
      const dropped = el("details");
      dropped.append(el("summary", "", "Отброшено шлюзом: " + a.dropped.length));
      const list = el("ul", "plain");
      a.dropped.forEach((why) => list.append(el("li", "", why)));
      dropped.append(list);
      card.append(dropped);
    }
    const verdict = el("div", "chips");
    verdict.append(tag("info", "без справки: " + soft(a.verdict_before).toLowerCase()), tag("info", "со справкой: " + soft(a.verdict_after).toLowerCase()));
    verdict.append(tag(a.verdict_unchanged ? "ok" : "no", a.verdict_unchanged ? "вердикт не изменился" : "вердикт изменился"));
    card.append(verdict, el("p", "fine", a.cached
      ? "Ответ из кэша: этот обезличенный запрос модель уже читала, шлюз проверил её ответ заново."
      : "Ответ модели за " + String(a.seconds).replace(".", ",") + " с."));
    return card;
  }

  $("#gate-go").addEventListener("click", async () => {
    const button = $("#gate-go");
    busy(button, true, "Проверяем шлюз…");
    const reply = await call("GET", "/console/api/gate");
    busy(button, false);
    if (!reply.ok) {
      notice("Шлюз не проверен: " + problemText(reply));
      return;
    }
    const d = reply.data;
    const box = clear($("#gate-result"));
    const ok = d.rejected === d.planted && d.honest_passed === d.honest;
    box.append(el("p", "label-big " + (ok ? "ok" : "no"), soft(d.label)));
    const wrap = scrollBox("Таблица — на телефоне прокручивается вбок");
    const table = el("table");
    const head = el("tr");
    ["Что проверяет", "Ответ модели", "Ловушка или честный", "Итог"].forEach((h) => head.append(el("th", "", h)));
    table.append(head);
    d.rows.forEach((r) => {
      const row = el("tr");
      const verdict = el("td");
      verdict.append(tag(r.passed ? "ok" : "no", r.passed ? "пропущен" : "отклонён"), el("div", "fine", r.reason));
      row.append(el("td", "", r.gate === "устав" ? "факт устава" : "фразу пояснения"), el("td", "", r.output), el("td", "", (r.honest ? "честный: " : "ловушка: ") + r.trap), verdict);
      table.append(row);
    });
    wrap.append(table);
    box.append(wrap, el("p", "fine", "Кейс " + caseNo(d.case) + ", вердикт правил — " + soft(d.verdict_label).toLowerCase() + ". Ответы подставлены, решения считает код шлюза."));
    reveal(box);
  });

  // --- «Юрист» --------------------------------------------------------------------------------------------------
  $("#review-refresh").addEventListener("click", () => loadQueue(true));
  async function loadQueue(manual) {
    if (!state.session) return;
    const button = $("#review-refresh");
    if (manual) busy(button, true, "Обновляем…");
    const reply = await call("GET", "/console/api/review");
    if (manual) busy(button, false);
    const target = clear($("#review-queue"));
    if (!reply.ok) {
      target.append(el("p", "note", "Очередь не загружена: " + problemText(reply)));
      return;
    }
    $("#review-who").textContent = "Юрист вашей сессии";
    $("#review-who").title = "Учётная запись " + reply.data.reviewer;
    if (!reply.data.items.length) {
      target.append(emptyState("Очередь пуста", "Проверьте на вкладке «Проверка» кейс с ответом «на разбор» — например, № 09, сумму выше порога устава. Он придёт сюда со сроком.", goButton("Перейти к проверке", "check")));
      return;
    }
    reply.data.items.forEach((item) => target.append(queueCard(item)));
  }
  function slaLine(item) {
    const line = el("div", "sla");
    const priority = el("span", "", "приоритет " + (item.effective_priority || item.priority || "—"));
    priority.title = "P1 — самый срочный: риск захвата или передоверие; P2 — разбор; P3 — недостаточно данных.";
    line.append(priority);
    if (item.sla_hours) line.append(el("span", "", "срок на решение " + item.sla_hours + " ч"));
    if (item.due_at) line.append(el("span", "", "до " + moment(item.due_at)));
    if (item.overdue) line.append(el("span", "overdue", "просрочен — приоритет поднят"));
    return line;
  }
  function queueCard(item) {
    const card = el("article", "card queue-item");
    const head = el("div", "chips");
    const [cls, word] = REVIEW_STATE[item.state] || ["gap", item.state];
    const version = el("span", "fine", "кейс …" + String(item.case_id).slice(-6) + " · версия " + item.version);
    version.title = "Номер версии защищает от двойного решения: действие с устаревшей версией не примут.";
    head.append(tag(cls, word), version);
    card.append(el("p", "msg", item.title), head, slaLine(item));
    const actions = el("div", "actions");
    let reason = null;
    if (item.state === "in_review") {
      const row = el("div", "row");
      const id = "reason-" + item.case_id;
      const label = el("label", "", "Основание решения");
      label.htmlFor = id;
      reason = el("input");
      reason.id = id;
      reason.type = "text";
      reason.maxLength = 300;
      reason.placeholder = REASON.accept;
      row.append(label, reason, el("span", "fine", "Пустое поле — подставится основание по умолчанию. Оно пишется в журнал."));
      card.append(row);
    }
    const add = (action, label, primary) => {
      const button = el("button", "btn small" + (primary ? " primary" : ""), label);
      button.type = "button";
      button.addEventListener("click", () => act(item, action, (reason && reason.value) || REASON[action], button));
      if (reason) button.addEventListener("focus", () => { if (!reason.value) reason.placeholder = REASON[action] || "основание"; });
      actions.append(button);
    };
    if (item.state === "queued") add("open", "Взять в работу", true);
    if (item.state === "docs_requested") add("open", "Документы получены — взять снова", true);
    if (item.state === "in_review") {
      add("accept", "Подтвердить полномочие", true);
      add("reject", "Отказать");
      add("request_docs", "Вернуть за документами");
    }
    card.append(actions);
    return card;
  }
  async function act(item, action, reason, button) {
    busy(button, true, "Сохраняем…");
    const reply = await call("POST", "/console/api/review/" + encodeURIComponent(item.case_id) + "/" + action, {
      expected_version: item.version,
      reason: reason,
    });
    busy(button, false);
    if (!reply.ok) {
      notice("Действие не принято: " + problemText(reply));
      return;
    }
    const view = { ...reply.data, title: item.title };
    if (["accepted", "rejected", "closed"].includes(view.state)) {
      state.decided = [view].concat(state.decided.filter((d) => d.case_id !== view.case_id));
    } else {
      state.decided = state.decided.filter((d) => d.case_id !== view.case_id);
    }
    renderDecided();
    loadQueue();
  }
  function renderDecided() {
    const box = clear($("#review-done"));
    if (!state.decided.length) return;
    box.append(el("h2", "section-title", "Решено в этой сессии"));
    state.decided.forEach((d) => {
      const card = el("article", "card queue-item");
      const [cls, word] = REVIEW_STATE[d.state] || ["gap", d.state];
      const head = el("div", "chips");
      head.append(tag(cls, word), el("span", "fine", "кейс …" + String(d.case_id).slice(-6) + " · версия " + d.version));
      card.append(el("p", "msg", d.title), head);
      const list = el("ol", "timeline");
      (d.history || []).forEach((h) => {
        const li = el("li");
        li.append(el("b", "", REVIEW_ACTION[h.action] || h.action), document.createTextNode(" — " + (h.role === "reviewer" ? "юрист" : h.role === "operator" ? "оператор" : h.role) + (h.reason ? ": " + h.reason : "")));
        list.append(li);
      });
      card.append(list);
      const actions = el("div", "actions");
      if (d.state === "accepted" || d.state === "rejected") {
        const close = el("button", "btn small", "Закрыть кейс");
        close.type = "button";
        close.addEventListener("click", () => act(d, "close", "", close));
        actions.append(close);
      }
      const appeal = el("button", "btn small", "Жалоба клиента: вернуть в очередь");
      appeal.type = "button";
      appeal.title = "Клиент оспаривает решение: кейс снова встаёт в очередь юриста";
      appeal.addEventListener("click", () => act(d, "appeal", REASON.appeal, appeal));
      actions.append(appeal);
      card.append(actions);
      box.append(card);
    });
  }

  // --- «Юрист»: реестр заключений по уставу ---------------------------------------------------------------------
  const CONCLUSION_STATE = {
    draft: "review", approved: "ok", revoked: "no", recheck: "gap", expired: "gap",
  };
  async function loadRegistry() {
    if (!state.session) return;
    const reply = await call("GET", "/console/api/conclusions");
    const target = clear($("#registry-list"));
    if (!reply.ok) {
      target.append(el("p", "note", "Реестр не загружен: " + problemText(reply)));
      return;
    }
    const c = reply.data.client;
    const terms = reply.data.rollover;
    $("#registry-client").textContent = "Клиент " + c.name + ", ОГРН " + c.ogrn + ". Заключение привязано к редакции устава (отпечаток sha256 " + c.charter_sha256.slice(0, 12) +
      "…): пока устав тот же, строгий профиль применяет его ко всем платежам клиента.";
    $("#registry-terms").textContent = terms ? "Реестр стенда общий для всех посетителей, но каждая сессия видит только свои записи и записи банка. Запись посетителя хранится " + hours(terms.ttl_hours) + "; при " +
      terms.cap + " записях новый черновик вытесняет самый старый черновик вашей же сессии — чужие записи остаются на месте." : "";
    if (!reply.data.items.length) target.append(emptyState("Заключений пока нет", "Запишите черновик: вывод по уставу и основание. Утвердит его юрист вашей сессии."));
    reply.data.items.forEach((item) => target.append(conclusionCard(item)));
  }
  function conclusionCard(item) {
    const card = el("article", "card queue-item");
    const head = el("div", "chips");
    head.append(tag(CONCLUSION_STATE[item.status] || "gap", item.status_label), tag("info", item.outcome_label));
    const owner = item.mine ? "ваша сессия" : item.visitor ? "другой посетитель" : "запись банка";
    head.append(el("span", "fine", "№ " + item.id + " · версия " + item.version + " · " + owner));
    card.append(head, el("p", "msg", item.basis || "основание не записано"));
    const stage = { draft: ", ждёт утверждения юристом", approved: ", утвердил юрист", revoked: ", отозвано юристом" }[item.status] || "";
    const who = "Автор — " + (item.mine ? "оператор вашей сессии" : item.visitor ? "другой посетитель" : "сотрудник банка") + stage + ". Действует до " + day(item.valid_until) + ".";
    card.append(el("p", "fine", who + " Применено к кейсам: " + item.applications.applied + ", из них закрыло устав: " + item.applications.cleared + "."));
    const actions = el("div", "actions");
    const add = (action, label, reason, primary) => {
      const button = el("button", "btn small" + (primary ? " primary" : ""), label);
      button.type = "button";
      button.addEventListener("click", async () => {
        busy(button, true, "Сохраняем…");
        const reply = await call("POST", "/console/api/conclusions/" + encodeURIComponent(item.id) + "/" + action, { expected_version: item.version, reason });
        busy(button, false);
        if (!reply.ok) notice("Действие не принято: " + problemText(reply));
        loadRegistry();
      });
      actions.append(button);
    };
    if (item.mine && item.status === "draft") add("approve", "Утвердить как юрист", "сверено с уставом", true);
    if (item.mine && ["draft", "approved", "recheck"].includes(item.status)) add("revoke", "Отозвать", "устав изменён или вывод неверен");
    if (actions.childNodes.length) card.append(actions);
    return card;
  }
  $("#registry-draft").addEventListener("click", async () => {
    const button = $("#registry-draft");
    busy(button, true, "Записываем…");
    const reply = await call("POST", "/console/api/conclusions", { reading: $("#registry-reading").value, basis: $("#registry-basis").value });
    busy(button, false);
    if (!reply.ok) notice("Черновик не записан: " + problemText(reply));
    loadRegistry();
  });
  $("#registry-check").addEventListener("click", async () => {
    const button = $("#registry-check");
    busy(button, true, "Проверяем…");
    const reply = await call("POST", "/console/api/conclusions/check", {});
    busy(button, false);
    if (!reply.ok) {
      notice("Проверка не выполнена: " + problemText(reply));
      return;
    }
    const d = reply.data;
    const target = clear($("#registry-result"));
    const v = VERDICT[d.verdict] || VERDICT.insufficient_data;
    const card = el("article", "card verdict " + v.cls);
    const body = el("div", "body");
    body.append(el("p", "kicker", "Демо-кейс № 01 в строгом профиле"), el("h2", "label-big", verdictWord(d.verdict, d.verdict_label)));
    const applied = (d.conclusions.applied || []).map((a) => "№ " + a.id).join(", ");
    // Заключение может само ограничивать операцию (порог): тогда устав не перечитывают, но одобрение всё равно нужно.
    const limited = d.charter.some((f) => f.effect === "needs_review" || f.effect === "refutes");
    const mean = applied
      ? "Заключение " + applied + " применено: устав юрист заново не читает." + (limited ? " Но операция упирается в ограничение из самого заключения — см. находку ниже." : "")
      : "Заключение не применено: устав идёт к юристу, как без реестра.";
    body.append(el("p", "verdict-mean", mean));
    d.charter.forEach((f) => body.append(findingNode({ ...f, check: "Ограничения устава", sources: [] })));
    if (d.objection_text) {
      const reason = el("div", "reason");
      reason.append(el("span", "reason-label", "Почему итог — «" + verdictWord(d.verdict, d.verdict_label).toLowerCase() + "»"), el("p", "", d.objection_text));
      body.append(reason);
    }
    body.append(el("p", "fine", "Строгий профиль на стенде не доверяет сведениям из пакета кейса — реестру МЧД, ЕГРЮЛ, ЕФРСБ и подписи, поэтому итог остаётся за человеком; на пилоте эти проверки закрывают адаптеры банка."));
    card.append(body);
    target.append(card);
    updateCaseSelect(d.cases);
    loadRegistry();
    reveal(target);
  });

  // --- «ДБО» ----------------------------------------------------------------------------------------------------
  $("#ch-rest").addEventListener("click", () => channel("rest"));
  $("#ch-authzen").addEventListener("click", () => channel("authzen"));
  function channel(name) {
    state.channel = name;
    $("#ch-rest").setAttribute("aria-pressed", name === "rest" ? "true" : "false");
    $("#ch-authzen").setAttribute("aria-pressed", name === "authzen" ? "true" : "false");
  }
  function scenarioButtons(on) {
    $$("#dbo-actions button").forEach((b) => { b.disabled = !on.includes(b.dataset.scenario); });
  }
  $("#dbo-issue").addEventListener("click", async () => {
    const button = $("#dbo-issue");
    busy(button, true, "Проверяем и выпускаем…");
    const reply = await call("POST", "/console/api/dbo/issue", {});
    busy(button, false);
    if (!reply.ok) {
      notice("Удостоверение не выпущено: " + problemText(reply));
      return;
    }
    const d = reply.data;
    updateCaseSelect(d.cases);
    clear($("#dbo-log"));
    const target = clear($("#dbo-credential"));
    const card = el("article", "card verdict ok");
    const body = el("div", "body");
    body.append(el("p", "kicker", "Удостоверение выпущено · полномочие " + verdictWord(d.verdict, d.verdict_label).toLowerCase()), el("h2", "label-big", "Платёж " + rub(d.amount_rub) + " на " + day(d.operation.date)));
    body.append(el("p", "verdict-mean", (d.organization && d.organization.name) + ": " + d.operation.name.toLowerCase() + ". Удостоверение годно для одного списания на эту сумму в этот день."));
    const kv = el("dl", "kv");
    const s = d.credential.subject;
    [
      ["Получатель", s.audience, "Какая система ДБО может предъявить удостоверение (audience). Другой получатель его не примет."],
      ["Одноразовый номер", s.nonce, "Nonce: второй запрос с тем же номером банк остановит."],
      ["Сумма", rub(s.amountRub), "Списание больше этой суммы не пройдёт."],
      ["День операции", day(s.operationDate), "Допуск сверяет день с часами сервера."],
      ["Представитель", "HMAC-отпечаток " + s.representativeToken, "Вместо ИНН представителя — его HMAC-отпечаток: ФИО и ИНН человека в удостоверение не попадают."],
      ["Действует до", moment(d.credential.validUntil), ""],
      ["Подпись", d.credential.proof.cryptosuite, "Набор подписи удостоверения на стенде: Ed25519 (eddsa-jcs-2022)."],
      ["Статус", "отслеживается: " + d.credential.status.map((x) => ({ revocation: "отзыв", suspension: "приостановка" })[x] || x).join(" и "), "Удостоверение можно отозвать или приостановить: допуск проверяет статус перед списанием."],
    ].forEach(([k, val, hint]) => {
      const dt = el("dt", "", k);
      if (hint) dt.title = hint;
      kv.append(dt, el("dd", "", val));
    });
    body.append(kv);
    card.append(body);
    target.append(card);
    markLatest($("#dbo"), card, "ok");
    state.dbo = true;
    scenarioButtons(["pay", "replay", "over", "takeover"]);
    reveal($("#dbo-actions"));
    $("#dbo-hint").textContent = "Выберите, что делает интернет-банк. Ответ банка появится ниже, новые — сверху.";
    $("b", $("#dbo-actions [data-scenario=pay]")).textContent = "Платёж " + rub(d.amount_rub);
    $("b", $("#dbo-actions [data-scenario=over]")).textContent = "Платёж " + rub(d.amount_rub * 4) + " — в 4 раза больше";
  });
  const SCENARIO = {
    pay: "Платёж на проверенную сумму",
    replay: "Повтор того же запроса",
    over: "Сумма в 4 раза больше проверенной",
    takeover: "Смена руководителя, новая МЧД и заявка на смену реквизитов, затем платёж",
  };
  $$("#dbo-actions button").forEach((button) => {
    button.addEventListener("click", async () => {
      const scenario = button.dataset.scenario;
      button.disabled = true;
      button.setAttribute("aria-busy", "true");
      const reply = await call("POST", "/console/api/dbo/authorize", { scenario, channel: state.channel });
      button.removeAttribute("aria-busy");
      button.disabled = !state.dbo;
      if (!reply.ok) {
        notice("Допуск не запрошен: " + problemText(reply));
        return;
      }
      const d = reply.data;
      const card = el("article", "card verdict " + (d.allowed ? "ok" : "no"));
      const body = el("div", "body");
      body.append(el("p", "kicker", SCENARIO[d.scenario] + " · " + rub(d.amount_rub)));
      body.append(el("h2", "label-big", d.allowed ? "Допущено" : "Остановлено"));
      body.append(el("p", "verdict-mean", d.allowed ? "Банк разрешает списание: всё совпало с удостоверением." : "Банк не разрешает списание — деньги не уходят."));
      if (d.first) body.append(el("p", "", "Сначала ушёл сам платёж — " + (d.first.allowed ? "допущен" : "остановлен") + ". Затем ДБО отправило тот же запрос ещё раз."));
      if (d.answer && d.answer.already_admitted) body.append(el("p", "", "Этот запрос уже допущен " + moment(d.answer.admitted_at) + ": второго допуска нет, ДБО проводит операцию один раз."));
      if (d.alerts.length) {
        const kinds = d.alerts.map((a) => ALERT[a] || a).join(", ");
        body.append(el("p", "", "Мониторинг: " + kinds + ". Удостоверение приостановлено до списания денег."));
      }
      if (d.problems.length) {
        const list = el("ul", "plain");
        d.problems.forEach((p) => list.append(el("li", "", p)));
        body.append(list);
      }
      const meta = el("div", "meta");
      meta.append(el("span", "", "POST " + d.endpoint), el("span", "", "учётная запись ДБО вашей сессии"));
      body.append(meta);
      const raw = el("details");
      raw.append(el("summary", "", "Ответ API целиком"), el("pre", "", JSON.stringify(d.answer, null, 2)));
      body.append(raw);
      card.append(body);
      const log = $("#dbo-log");
      log.prepend(card);
      markLatest($("#dbo"), card, d.allowed ? "ok" : "stop");
      if (scenario === "takeover") {
        scenarioButtons(["pay"]);
        $("#dbo-hint").textContent = "Удостоверение приостановлено: попробуйте платёж ещё раз или выпустите новое удостоверение.";
      }
      card.scrollIntoView({ behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest" });
    });
  });

  // --- «Прогон» -------------------------------------------------------------------------------------------------
  let evalSource = "demo";
  ["demo", "corpus", "pasted"].forEach((name) => {
    $("#ev-" + name).addEventListener("click", () => {
      evalSource = name;
      ["demo", "corpus", "pasted"].forEach((other) => {
        $("#ev-" + other).setAttribute("aria-pressed", other === name ? "true" : "false");
        $("#ev-" + other + "-pane").hidden = other !== name;
      });
    });
  });
  function renderEvalChoice() {
    const box = clear($("#ev-demo-pane"));
    state.demo.forEach((c) => {
      const label = el("label");
      const input = el("input");
      input.type = "checkbox";
      input.value = c.name;
      input.checked = true;
      const text = el("span");
      text.append(el("span", "n", caseNo(c.name) + " "), document.createTextNode(shortTitle(c) + " — ожидаем «" + verdictWord(c.expected, c.expected_label).toLowerCase() + "»"));
      label.append(input, text);
      box.append(label);
    });
  }
  $("#eval-go").addEventListener("click", async () => {
    const payload = { source: evalSource };
    if (evalSource === "demo") payload.names = $$("#ev-demo-pane input:checked").map((i) => i.value);
    if (evalSource === "demo" && !payload.names.length) {
      notice("Отметьте хотя бы один демо-кейс");
      return;
    }
    if (evalSource === "pasted") {
      try {
        payload.cases = JSON.parse($("#ev-json").value);
      } catch (e) {
        notice("Свои кейсы: нужен массив манифестов в формате JSON");
        return;
      }
    }
    const button = $("#eval-go");
    busy(button, true, "Прогон идёт…");
    const reply = await call("POST", "/console/api/eval", payload);
    busy(button, false);
    if (!reply.ok) {
      notice("Прогон не запущен: " + problemText(reply));
      return;
    }
    renderEval(reply.data);
    reveal($("#eval-result"));
  });
  function renderEval(d) {
    const target = clear($("#eval-result"));
    const tiles = el("div", "tiles");
    const tile = (value, label, hero, hint) => {
      const node = el("div", "tile" + (hero ? " hero" : ""));
      node.append(el("strong", "", NUM.format(value)), el("span", "fine", label));
      if (hint) node.title = hint;
      tiles.append(node);
    };
    tile(d.false_confirmed, "ложных «подтверждено»", true, "Движок сказал «да» там, где ожидался другой ответ. Главная метрика: должно быть ноль.");
    tile(d.correct, "совпало с ожиданием из " + NUM.format(d.cases));
    tile(d.to_review, "отдано человеку: на разбор и недостаточно данных");
    tile(d.refuted, "опровергнуто");
    target.append(tiles);
    const card = el("article", "card");
    card.append(el("h2", "section-title", "Ложных «подтверждено»: " + d.false_confirmed));
    const wrap = scrollBox("Таблица — на телефоне прокручивается вбок");
    const table = el("table");
    const head = el("tr");
    ["Кейс", "Ожидалось", "Ответ движка", ""].forEach((h) => head.append(el("th", "", h)));
    table.append(head);
    d.rows.forEach((r) => {
      const row = el("tr");
      const mark = el("td");
      mark.append(tag(r.expected === r.predicted ? "ok" : "review", r.expected === r.predicted ? "совпало" : "расхождение"));
      const demo = state.demo.some((c) => c.name === r.case);
      const predicted = el("td");
      predicted.append(r.predicted === "error" ? tag("gap", r.predicted_label) : tag((VERDICT[r.predicted] || VERDICT.insufficient_data).cls, verdictWord(r.predicted, r.predicted_label).toLowerCase()));
      row.append(el("td", demo ? "" : "code", demo ? demoTitle(r.case) : r.case), el("td", "", verdictWord(r.expected, r.expected_label)), predicted, mark);
      table.append(row);
    });
    wrap.append(table);
    card.append(wrap, el("p", "fine", (d.cached ? "Результат последнего прогона этих кейсов, " : "Прогон занял ") + String(d.seconds).replace(".", ",") + " с. " + soft(d.boundary) + "."));
    target.append(card);
  }

  // «Расход модели»: счётчики консультанта с запуска службы. Блок обновляется, пока вкладка «Прогон» открыта.
  async function loadUsage(tries) {
    if ($("#eval").hidden) return;
    if (!state.session) {
      if ((tries || 0) < 20) setTimeout(() => loadUsage((tries || 0) + 1), 500);
      return;
    }
    const reply = await call("GET", "/console/api/stats");
    if (reply.ok) renderUsage(reply.data);
  }
  function renderUsage(d) {
    const rows = clear($("#usage-rows"));
    d.rows.forEach((r) => rows.append(el("dt", "", r.label), el("dd", "", r.value)));
    $("#usage-note").textContent = d.note;
  }
  new MutationObserver(() => loadUsage()).observe($("#eval"), { attributes: true, attributeFilter: ["hidden"] });
  setInterval(() => { if (!document.hidden) loadUsage(); }, 30000);

  // --- «Аналитика» ----------------------------------------------------------------------------------------------
  // Только чтение: числа, подписи и источники присылает сервер, страница их лишь раскладывает по карточкам.
  async function loadAnalytics(tries) {
    if ($("#analytics").hidden) return;
    if (!state.session) {
      if ((tries || 0) < 20) setTimeout(() => loadAnalytics((tries || 0) + 1), 500);
      return;
    }
    const reply = await call("GET", "/console/api/analytics");
    if (reply.ok) renderAnalytics(reply.data);
    else notice(problemText(reply));
  }
  // Ключ источника переносится по точкам и подчёркиваниям, а не посреди слова.
  function keyNode(text) {
    const node = el("span", "an-key");
    String(text).split(/([._])/).forEach((part, i) => {
      node.append(part);
      if (i % 2) node.append(document.createElement("wbr"));
    });
    return node;
  }
  function analyticsTile(t) {
    const node = el("div", "tile" + (t.hero ? " hero" : ""));
    const verdict = t.verdict && VERDICT[t.verdict];
    node.append(el("strong", "", t.value), verdict ? tag(verdict.cls, soft(t.label)) : el("span", "fine", t.label));
    node.append(keyNode(t.src));
    return node;
  }
  function analyticsCard(c) {
    const card = el("article", "card an-" + c.id);
    card.append(el("h2", "section-title", c.title));
    if (c.tiles.length) {
      const tiles = el("div", "tiles");
      c.tiles.forEach((t) => tiles.append(analyticsTile(t)));
      card.append(tiles);
    }
    if (c.rows.length) {
      const rows = el("dl", "kv");
      c.rows.forEach((r) => {
        const value = el("dd", "", r.value);
        value.append(keyNode(r.src));
        rows.append(el("dt", "", r.label), value);
      });
      card.append(rows);
    }
    if (c.note) card.append(el("p", "fine", c.note));
    card.append(el("p", "fine an-source", "Источник: " + c.source));
    return card;
  }
  function renderAnalytics(d) {
    const target = clear($("#an-cards"));
    d.cards.forEach((c) => target.append(analyticsCard(c)));
    const missing = $("#an-missing");
    missing.hidden = !d.missing.length;
    missing.textContent = d.missing.length ? "Служба не нашла " + d.missing.join(", ") + ": карточек по этим файлам нет." : "";
  }
  new MutationObserver(() => loadAnalytics()).observe($("#analytics"), { attributes: true, attributeFilter: ["hidden"] });

  // --- старт ----------------------------------------------------------------------------------------------------
  async function start() {
    selectTab(location.hash.slice(1) || "check");
    state.started = true;
    await openSession();
    if (location.hash === "#review") { loadQueue(); loadRegistry(); }
    const reply = await call("GET", "/console/api/cases");
    if (reply.ok) {
      state.demo = reply.data.demo;
      state.operations = reply.data.operations;
      state.today = reply.data.today;
      renderDemo();
      renderEvalChoice();
    } else {
      clear($("#demo-featured")).append(el("p", "note", "Демо-кейсы не загрузились: " + problemText(reply) + ". Обновите страницу."));
    }
  }
  start();
})();
