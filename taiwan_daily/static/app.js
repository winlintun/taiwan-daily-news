"use strict";

const STORAGE_KEY = "taiwanDaily.reading.v1";
const REMINDER_TIME = "08:00";
const REMINDER_MINUTES = 8 * 60;
const TIME_ZONE = "Asia/Taipei";

const elements = {
  date: document.querySelector("#taiwan-date"),
  refresh: document.querySelector("#refresh-button"),
  newsList: document.querySelector("#news-list"),
  newsStatus: document.querySelector("#news-status"),
  autoTranslateBanner: document.querySelector("#auto-translate-banner"),
  autoTranslateText: document.querySelector("#auto-translate-text"),
  progressCount: document.querySelector("#progress-count"),
  progressBar: document.querySelector("#progress-bar"),
  reminderPanel: document.querySelector(".reminder-panel"),
  reminderStatus: document.querySelector("#reminder-status"),
  notificationButton: document.querySelector("#notification-button"),
  weatherStatus: document.querySelector("#weather-status"),
  currentWeather: document.querySelector("#current-weather"),
  weatherForecast: document.querySelector("#weather-forecast"),
  weatherSource: document.querySelector("#weather-source"),
};

let articles = [];
let activeFilter = "all";
let state = loadState();
const translatedPages = new Map();
const expandedPageIds = new Set();
const translatingPageIds = new Set();
let autoTranslatePollTimer = null;

function loadState() {
  const fallback = { readIds: [], completedDates: {}, lastNotificationDate: null };
  try {
    const saved = JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
    if (!saved || typeof saved !== "object") return fallback;
    return {
      readIds: Array.isArray(saved.readIds) ? saved.readIds.filter((id) => typeof id === "string") : [],
      completedDates: saved.completedDates && typeof saved.completedDates === "object" ? saved.completedDates : {},
      lastNotificationDate: typeof saved.lastNotificationDate === "string" ? saved.lastNotificationDate : null,
    };
  } catch (_error) {
    return fallback;
  }
}

function saveState() {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch (_error) {
    elements.reminderStatus.textContent = "Browser သိမ်းဆည်းခွင့် မရသေးပါ။ ဖတ်ပြီးမှုကို ယခုအကြိမ်အတွက်သာ မှတ်ထားပါမည်။";
  }
}

function taiwanNow(date = new Date()) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: TIME_ZONE,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  const values = Object.fromEntries(parts.filter((part) => part.type !== "literal").map((part) => [part.type, part.value]));
  return {
    date: `${values.year}-${values.month}-${values.day}`,
    minutes: Number(values.hour) * 60 + Number(values.minute),
  };
}

function makeElement(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function createWeatherIcon(kind = "cloud") {
  const allowed = ["sun", "cloud-sun", "cloud", "fog", "drizzle", "rain", "snow", "thunder"];
  const selected = allowed.includes(kind) ? kind : "cloud";
  const icon = makeElement("span", `weather-icon weather-icon-${selected}`);
  icon.setAttribute("aria-hidden", "true");

  if (selected === "sun" || selected === "cloud-sun") {
    icon.append(makeElement("span", "weather-sun"));
  }
  if (selected !== "sun") {
    icon.append(makeElement("span", "weather-cloud"));
  }
  if (selected === "drizzle" || selected === "rain") {
    const drops = makeElement("span", "weather-drops");
    for (let index = 0; index < 3; index += 1) drops.append(document.createElement("i"));
    icon.append(drops);
  }
  if (selected === "snow") {
    const flakes = makeElement("span", "weather-flakes");
    for (let index = 0; index < 3; index += 1) flakes.append(document.createElement("i"));
    icon.append(flakes);
  }
  if (selected === "thunder") icon.append(makeElement("span", "weather-bolt"));
  if (selected === "fog") {
    const fog = makeElement("span", "weather-fog-lines");
    for (let index = 0; index < 3; index += 1) fog.append(document.createElement("i"));
    icon.append(fog);
  }
  return icon;
}

async function fetchJson(url, options = {}) {
  const headers = { Accept: "application/json", ...(options.headers || {}) };
  const response = await fetch(url, { ...options, headers });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail || "ဝန်ဆောင်မှုကို ချိတ်ဆက်၍မရပါ။");
  return payload;
}

function createSpinner() {
  const spinner = makeElement("span", "translate-spinner");
  spinner.setAttribute("aria-hidden", "true");
  return spinner;
}

function createTranslationLoader(message) {
  const loader = makeElement("div", "translation-loader");
  const header = makeElement("div", "translation-loader-header");
  header.append(createSpinner(), makeElement("p", "page-reader-status", message));
  const lines = makeElement("div", "skeleton-lines");
  lines.setAttribute("aria-hidden", "true");
  lines.append(
    makeElement("div", "skeleton-line"),
    makeElement("div", "skeleton-line medium"),
    makeElement("div", "skeleton-line short"),
  );
  loader.append(header, lines);
  return loader;
}

function renderNewsSkeletons(count = 3) {
  elements.newsList.replaceChildren();
  for (let index = 0; index < count; index += 1) {
    const card = makeElement("li", "skeleton-card");
    card.append(createTranslationLoader("သတင်းများကို ရယူပြီး မြန်မာဘာသာပြန်နေပါသည်…"));
    elements.newsList.append(card);
  }
}

function stopAutoTranslatePolling() {
  if (autoTranslatePollTimer !== null) {
    window.clearInterval(autoTranslatePollTimer);
    autoTranslatePollTimer = null;
  }
}

function updateAutoTranslateBanner(status) {
  if (!elements.autoTranslateBanner || !elements.autoTranslateText) return;
  if (status && status.in_progress) {
    const completed = Number(status.completed || 0);
    const total = Number(status.total || 0);
    const modelSuffix = status.model ? ` (${status.model})` : "";
    const progressText = total > 0 ? ` (${completed}/${total})` : "";
    elements.autoTranslateText.textContent = `သတင်းအပြည့်အစုံများကို အလိုအလျောက် ဘာသာပြန်နေပါသည်${progressText}${modelSuffix}…`;
    elements.autoTranslateBanner.hidden = false;
  } else {
    elements.autoTranslateBanner.hidden = true;
  }
}

async function pollAutoTranslateStatus() {
  try {
    const status = await fetchJson("/api/news/translate-status");
    updateAutoTranslateBanner(status);
    if (!status.in_progress) {
      stopAutoTranslatePolling();
    }
  } catch (_error) {
    stopAutoTranslatePolling();
    if (elements.autoTranslateBanner) elements.autoTranslateBanner.hidden = true;
  }
}

function startAutoTranslatePolling() {
  pollAutoTranslateStatus();
  if (autoTranslatePollTimer === null) {
    autoTranslatePollTimer = window.setInterval(pollAutoTranslateStatus, 3500);
  }
}

async function loadTranslatedPage(article, buttonElement, containerElement) {
  if (translatingPageIds.has(article.id)) return;
  if (expandedPageIds.has(article.id) && translatedPages.has(article.id)) {
    expandedPageIds.delete(article.id);
    renderNews();
    return;
  }
  if (translatedPages.has(article.id)) {
    expandedPageIds.add(article.id);
    renderNews();
    return;
  }
  translatingPageIds.add(article.id);
  buttonElement.disabled = true;
  buttonElement.classList.add("is-translating");
  buttonElement.replaceChildren(createSpinner(), document.createTextNode("ဖတ်ယူနေပါသည်…"));
  containerElement.hidden = false;
  containerElement.replaceChildren(
    createTranslationLoader("သိမ်းဆည်းထားသော မြန်မာဘာသာပြန်ကို ဖတ်ယူနေပါသည်…")
  );
  try {
    const payload = await fetchJson("/api/news/translate-page", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        url: article.url,
        title: article.original_title || article.title,
        kind: "news",
        source: article.source || "",
        category: article.category || "",
        published_at: article.published_at || "",
      }),
    });
    translatingPageIds.delete(article.id);
    if (payload.translated === false || !(Array.isArray(payload.paragraphs) && payload.paragraphs.length)) {
      containerElement.replaceChildren(
        makeElement(
          "p",
          "translation-note",
          `${payload.detail || "ဤသတင်းကို မြန်မာဘာသာ မပြန်ရသေးပါ။"} — မူရင်းသတင်းလင့်ခ်တွင် တိုက်ရိုက်ဖတ်နိုင်ပါသည်။`
        )
      );
      buttonElement.disabled = false;
      buttonElement.classList.remove("is-translating");
      buttonElement.textContent = "မြန်မာဘာသာပြန် ဖတ်ရန်";
      return;
    }
    translatedPages.set(article.id, payload);
    expandedPageIds.add(article.id);
    article.has_saved_page = true;
    setRead(article.id, true);
  } catch (error) {
    translatingPageIds.delete(article.id);
    if (article.summary && /[\u1000-\u109f]/.test(article.summary)) {
      const fallbackPayload = {
        url: article.url,
        translated_title: article.title,
        paragraphs: [article.summary],
        cached: true,
        translator_model: article.translator_model || "Saved Translation",
      };
      translatedPages.set(article.id, fallbackPayload);
      expandedPageIds.add(article.id);
      setRead(article.id, true);
      return;
    }
    containerElement.replaceChildren(
      makeElement("p", "translation-note", `${error.message} — မူရင်းသတင်းလင့်ခ်တွင် တိုက်ရိုက်ဖတ်နိုင်ပါသည်။`)
    );
    buttonElement.disabled = false;
    buttonElement.classList.remove("is-translating");
    buttonElement.textContent = "မြန်မာဘာသာပြန် ဖတ်ရန်";
  }
}

function formatDate(value, includeTime = true) {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "ရက်စွဲမသိ";
  return new Intl.DateTimeFormat("my-MM", {
    timeZone: TIME_ZONE,
    month: "short",
    day: "numeric",
    ...(includeTime ? { hour: "2-digit", minute: "2-digit", hourCycle: "h23" } : {}),
  }).format(date);
}

function setStatus(element, message, isError = false) {
  element.textContent = message;
  element.classList.toggle("error", isError);
  element.hidden = !message;
}

async function loadNews(forceRefresh = false) {
  elements.refresh.disabled = true;
  elements.refresh.textContent = "ရယူနေပါသည်…";
  setStatus(elements.newsStatus, "နောက်ဆုံးသတင်းများကို ရယူပြီး ဘာသာပြန်နေပါသည်…");
  if (!articles.length || forceRefresh) {
    renderNewsSkeletons(3);
  }
  try {
    const payload = await fetchJson(`/api/news${forceRefresh ? "?force_refresh=true" : ""}`);
    articles = Array.isArray(payload.articles) ? payload.articles.slice(0, 10) : [];
    const notes = Array.isArray(payload.errors) ? payload.errors : [];
    const updated = payload.fetched_at ? `နောက်ဆုံးအပ်ဒိတ် — ${formatDate(payload.fetched_at)}` : "";
    const provider = payload.provider ? `ရင်းမြစ် — ${payload.provider}` : "";
    setStatus(elements.newsStatus, [...notes, provider, updated].filter(Boolean).join(" · "), notes.length > 0);
    renderNews();
    updateCompletion();
    if (payload.auto_translate && payload.auto_translate.active) {
      startAutoTranslatePolling();
    } else {
      pollAutoTranslateStatus();
    }
  } catch (error) {
    articles = [];
    renderNews();
    setStatus(elements.newsStatus, `${error.message} နောက်မှ ပြန်စမ်းပါ။`, true);
  } finally {
    elements.refresh.disabled = false;
    elements.refresh.textContent = "သတင်းအသစ် ရယူမည်";
  }
}

function renderNews() {
  elements.newsList.replaceChildren();
  const readIds = new Set(state.readIds);
  const readCount = articles.filter((article) => readIds.has(article.id)).length;
  elements.progressCount.textContent = `${readCount} / ${articles.length}`;
  elements.progressBar.style.width = articles.length ? `${(readCount / articles.length) * 100}%` : "0%";

  const visible = articles.filter((article) => {
    if (activeFilter === "read") return readIds.has(article.id);
    if (activeFilter === "unread") return !readIds.has(article.id);
    return true;
  });
  if (!visible.length) {
    const message = articles.length ? "ဤစာရင်းတွင် သတင်းမရှိပါ။" : "ယခုအချိန်တွင် ပြရန်သတင်း မရှိပါ။";
    elements.newsList.append(makeElement("li", "empty-state", message));
    return;
  }

  visible.forEach((article) => {
    const originalIndex = articles.findIndex((item) => item.id === article.id);
    const isRead = readIds.has(article.id);
    const card = makeElement("li", `news-card${isRead ? " is-read" : ""}`);
    card.dataset.articleId = article.id;
    card.append(makeElement("span", "news-number", String(originalIndex + 1).padStart(2, "0")));

    const content = makeElement("article");
    const meta = makeElement("div", "news-meta");
    meta.append(makeElement("span", "news-category", article.category_label || "သတင်း"));
    meta.append(makeElement("span", "", article.source || "သတင်းရင်းမြစ်"));
    meta.append(makeElement("time", "", formatDate(article.published_at)));
    content.append(meta);
    content.append(makeElement("h3", "news-title", article.title || article.original_title));
    const summary = article.summary && article.summary !== article.title
      ? article.summary
      : article.has_saved_page
        ? "မြန်မာဘာသာပြန် အပြည့်အစုံ အသင့်ရှိပါသည် — အောက်ပါခလုတ်ကို နှိပ်၍ ဖတ်ရှုပါ။"
        : "အနှစ်ချုပ် မပါဝင်ပါ — အပြည့်အစုံဖတ်ရန် အောက်ပါခလုတ်ကို နှိပ်ပါ။";
    content.append(makeElement("p", "news-summary", summary));
    if (article.translation_error) {
      content.append(makeElement("p", "translation-note", `${article.translation_error} — မူရင်းခေါင်းစဉ်ကို ပြထားပါသည်။`));
    }

    const actions = makeElement("div", "news-actions");
    const readerPanel = makeElement("div", "page-reader");
    const savedPage = translatedPages.get(article.id);
    const isTranslating = translatingPageIds.has(article.id);
    const isExpanded = expandedPageIds.has(article.id) && Boolean(savedPage);
    readerPanel.hidden = !isExpanded && !isTranslating;

    const translateBtnLabel = isExpanded
      ? "အပြည့်အစုံ ပိတ်မည်"
      : (article.has_saved_page || savedPage)
        ? "သိမ်းထားပြီးသား အပြည့်အစုံ ဖတ်ရန်"
        : "မြန်မာဘာသာပြန် ဖတ်ရန်";
    const translateButton = makeElement(
      "button",
      `translate-button${isTranslating ? " is-translating" : ""}`,
      isTranslating ? undefined : translateBtnLabel
    );
    translateButton.type = "button";
    if (isTranslating) {
      translateButton.disabled = true;
      translateButton.replaceChildren(createSpinner(), document.createTextNode("ဘာသာပြန်နေပါသည်…"));
      readerPanel.append(
        createTranslationLoader("မူရင်းသတင်းစာမျက်နှာကို ရယူပြီး မြန်မာဘာသာပြန်နေပါသည်…")
      );
    }
    translateButton.addEventListener("click", () => loadTranslatedPage(article, translateButton, readerPanel));

    const link = makeElement("a", "news-link", "မူရင်းသတင်း ဖတ်ရန်");
    link.href = article.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.addEventListener("click", () => setRead(article.id, true));
    const button = makeElement("button", "read-button", isRead ? "မဖတ်ရသေးအဖြစ် ပြန်ထားမည်" : "ဖတ်ပြီးကြောင်း မှတ်မည်");
    button.type = "button";
    button.setAttribute("aria-pressed", String(isRead));
    button.addEventListener("click", () => setRead(article.id, !isRead));
    actions.append(translateButton, link, button);
    content.append(actions);

    if (isExpanded && savedPage) {
      const badgeText = savedPage.cached
        ? `Database မှ ယူထားသည် · ${savedPage.translator_model || "Local Model"}`
        : `ဘာသာပြန်ပြီး Database ထဲ သိမ်းပြီးပါပြီ · ${savedPage.translator_model || "Local Model"}`;
      readerPanel.append(makeElement("p", "page-reader-meta", badgeText));
      const paragraphs = Array.isArray(savedPage.paragraphs) ? savedPage.paragraphs : [];
      paragraphs.forEach((paragraph) => {
        readerPanel.append(makeElement("p", "page-reader-paragraph", paragraph));
      });
    }
    content.append(readerPanel);
    card.append(content);
    elements.newsList.append(card);
  });
}

function setRead(articleId, isRead) {
  const readIds = new Set(state.readIds);
  if (isRead) readIds.add(articleId);
  else readIds.delete(articleId);
  state.readIds = [...readIds];
  saveState();
  renderNews();
  updateCompletion();
}

function updateCompletion() {
  const today = taiwanNow().date;
  const complete = articles.length > 0 && articles.every((article) => state.readIds.includes(article.id));
  if (complete && !state.completedDates[today]) {
    state.completedDates[today] = true;
    saveState();
  }
  elements.reminderPanel.classList.toggle("completed", Boolean(state.completedDates[today]));
  if (state.completedDates[today]) {
    elements.reminderStatus.textContent = "ယနေ့ သတင်းဖတ်ရှုမှု ပြီးစီးပါပြီ။ မနက်ဖြန် မနက် ၈:၀၀ တွင် ပြန်သတိပေးပါမည်။";
  }
}

async function loadWeather() {
  setStatus(elements.weatherStatus, "မိုးလေဝသ ခန့်မှန်းချက် ရယူနေပါသည်…");
  try {
    const weather = await fetchJson("/api/weather");
    setStatus(elements.weatherStatus, weather.notice || "", Boolean(weather.notice));
    renderWeather(weather);
  } catch (error) {
    elements.currentWeather.replaceChildren();
    elements.weatherForecast.replaceChildren();
    setStatus(elements.weatherStatus, `${error.message} CWA တွင် တိုက်ရိုက်ကြည့်နိုင်ပါသည်။`, true);
  }
}

function renderWeather(weather) {
  elements.currentWeather.replaceChildren();
  elements.weatherForecast.replaceChildren();
  elements.weatherSource.textContent = `ခန့်မှန်းချက် — ${weather.source}`;
  const current = weather.current;
  const visual = makeElement("div", "current-weather-visual");
  visual.append(createWeatherIcon(current.icon));
  visual.append(makeElement("p", "current-temperature", `${Math.round(current.temperature)}°`));
  elements.currentWeather.append(visual);
  elements.currentWeather.append(makeElement("p", "current-condition", current.condition));
  const details = makeElement("dl", "weather-details");
  const values = [
    ["ခံစားရအပူချိန်", `${current.apparent_temperature}${current.temperature_unit}`],
    ["စိုထိုင်းဆ", `${current.humidity}${current.humidity_unit}`],
    ["လေတိုက်နှုန်း", `${current.wind_speed} ${current.wind_unit}`],
    ["အချိန်", formatDate(`${current.time}:00+08:00`)],
  ];
  values.forEach(([label, value]) => {
    const wrapper = document.createElement("div");
    wrapper.append(makeElement("dt", "", label), makeElement("dd", "", value));
    details.append(wrapper);
  });
  elements.currentWeather.append(details);

  weather.daily.slice(0, 7).forEach((day) => {
    const row = makeElement("div", "forecast-row");
    const date = new Date(`${day.date}T12:00:00+08:00`);
    const dateLabel = new Intl.DateTimeFormat("my-MM", { timeZone: TIME_ZONE, weekday: "short", day: "numeric", month: "short" }).format(date);
    row.append(makeElement("span", "forecast-date", dateLabel));
    const condition = makeElement("span", "forecast-condition");
    const conditionBody = makeElement("span", "forecast-condition-body");
    conditionBody.append(createWeatherIcon(day.icon), makeElement("span", "", day.condition));
    condition.append(conditionBody);
    if (day.precipitation_probability !== null) {
      condition.append(makeElement("span", "rain-chance", `မိုးဖွဲ ${day.precipitation_probability}%`));
    }
    row.append(condition);
    row.append(makeElement("span", "forecast-temperature", `${Math.round(day.temperature_max)}° / ${Math.round(day.temperature_min)}°`));
    elements.weatherForecast.append(row);
  });
}

function updateReminder() {
  const now = taiwanNow();
  const complete = Boolean(state.completedDates[now.date]);
  elements.reminderPanel.classList.toggle("completed", complete);
  if (complete) {
    updateCompletion();
    return;
  }
  if (now.minutes >= REMINDER_MINUTES) {
    elements.reminderStatus.textContent = "ယနေ့ ထိုင်ဝမ်သတင်းများကို ဖတ်ရန်အချိန်ရပါပြီ။ ဖတ်ပြီးတိုင်း မှတ်သားထားပါ။";
    if (state.lastNotificationDate !== now.date) {
      if ("Notification" in window && Notification.permission === "granted") {
        new Notification("ထိုင်ဝမ် နေ့စဉ်သတင်း", {
          body: `ယနေ့သတင်းများကို ဖတ်ရန်အချိန်ရပါပြီ။ နေ့စဉ်သတိပေးချိန် ${REMINDER_TIME}`,
        });
      }
      state.lastNotificationDate = now.date;
      saveState();
    }
  } else {
    elements.reminderStatus.textContent = `နေ့စဉ် ${REMINDER_TIME} (Taiwan အချိန်) တွင် သတိပေးပါမည်။ Browser ပိတ်ထားပါက ပြန်ဖွင့်ချိန်တွင် သတိပေးပါမည်။`;
  }
}

async function enableNotifications() {
  if (!("Notification" in window)) {
    elements.reminderStatus.textContent = "ဤBrowser တွင် Notification မရှိပါ။ Website ထဲက သတိပေးချက်ကိုသာ အသုံးပြုနိုင်ပါသည်။";
    elements.notificationButton.disabled = true;
    return;
  }
  try {
    const permission = await Notification.requestPermission();
    if (permission === "granted") {
      elements.notificationButton.textContent = "အသိပေးချက် ဖွင့်ပြီး";
      elements.notificationButton.disabled = true;
      updateReminder();
    } else {
      elements.reminderStatus.textContent = "Notification ခွင့်မပြုထားပါ။ Website ထဲတွင် နေ့စဉ်သတိပေးချက်ကိုတော့ ဆက်ပြပါမည်။";
    }
  } catch (_error) {
    elements.reminderStatus.textContent = "Notification ဖွင့်၍မရပါ။ Website ထဲက သတိပေးချက်ကိုသာ အသုံးပြုပါ။";
  }
}

function initialize() {
  elements.date.textContent = new Intl.DateTimeFormat("my-MM", {
    timeZone: TIME_ZONE,
    weekday: "long",
    year: "numeric",
    month: "long",
    day: "numeric",
  }).format(new Date());
  elements.refresh.addEventListener("click", () => loadNews(true));
  elements.notificationButton.addEventListener("click", enableNotifications);
  document.querySelectorAll(".filter-button").forEach((button) => {
    button.addEventListener("click", () => {
      activeFilter = button.dataset.filter;
      document.querySelectorAll(".filter-button").forEach((item) => {
        const selected = item === button;
        item.classList.toggle("active", selected);
        item.setAttribute("aria-pressed", String(selected));
      });
      renderNews();
    });
  });
  if ("Notification" in window && Notification.permission === "granted") {
    elements.notificationButton.textContent = "အသိပေးချက် ဖွင့်ပြီး";
    elements.notificationButton.disabled = true;
  }
  updateReminder();
  window.setInterval(updateReminder, 30000);
  Promise.allSettled([loadNews(), loadWeather()]);
}

initialize();
