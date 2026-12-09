(() => {
  const state = {
    announcements: [],
    topic: "all",
    query: "",
  };

  const listEl = document.getElementById("school-list");
  const statusEl = document.getElementById("school-status");
  const countEl = document.getElementById("school-count");
  const searchEl = document.getElementById("school-search-input");
  const refreshBtn = document.getElementById("refresh-school-button");
  const autoBannerEl = document.getElementById("school-auto-translate-banner");
  const autoTextEl = document.getElementById("school-auto-translate-text");
  const filterButtons = Array.from(document.querySelectorAll("#topic-filters .filter-button"));
  let autoTranslatePollTimer = null;

  function createSpinner() {
    const spinner = document.createElement("span");
    spinner.className = "translate-spinner";
    spinner.setAttribute("aria-hidden", "true");
    return spinner;
  }

  function createTranslationLoader(message) {
    const loader = document.createElement("div");
    loader.className = "translation-loader";
    const header = document.createElement("div");
    header.className = "translation-loader-header";
    const text = document.createElement("p");
    text.className = "page-reader-status";
    text.textContent = message;
    header.append(createSpinner(), text);
    const lines = document.createElement("div");
    lines.className = "skeleton-lines";
    lines.setAttribute("aria-hidden", "true");
    ["skeleton-line", "skeleton-line medium", "skeleton-line short"].forEach((cls) => {
      const bar = document.createElement("div");
      bar.className = cls;
      lines.appendChild(bar);
    });
    loader.append(header, lines);
    return loader;
  }

  function renderLoadingSkeletons(count = 3) {
    listEl.replaceChildren();
    for (let index = 0; index < count; index += 1) {
      const card = document.createElement("li");
      card.className = "skeleton-card";
      card.appendChild(
        createTranslationLoader("國立臺中科技大學 ကြေငြာချက်များကို ရယူပြီး ဘာသာပြန်နေပါသည်…")
      );
      listEl.appendChild(card);
    }
  }

  function stopAutoTranslatePolling() {
    if (autoTranslatePollTimer !== null) {
      window.clearInterval(autoTranslatePollTimer);
      autoTranslatePollTimer = null;
    }
  }

  function updateAutoTranslateBanner(status) {
    if (!autoBannerEl || !autoTextEl) return;
    if (status && status.in_progress) {
      const completed = Number(status.completed || 0);
      const total = Number(status.total || 0);
      const modelSuffix = status.model ? ` (${status.model})` : "";
      const progressText = total > 0 ? ` (${completed}/${total})` : "";
      autoTextEl.textContent = `ကျောင်းကြေငြာချက် အပြည့်အစုံများကို အလိုအလျောက် ဘာသာပြန်နေပါသည်${progressText}${modelSuffix}…`;
      autoBannerEl.hidden = false;
    } else {
      autoBannerEl.hidden = true;
    }
  }

  async function pollAutoTranslateStatus() {
    try {
      const resp = await fetch("/api/school/translate-status", {
        headers: { Accept: "application/json" },
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const status = await resp.json();
      updateAutoTranslateBanner(status);
      if (!status.in_progress) {
        stopAutoTranslatePolling();
      }
    } catch {
      stopAutoTranslatePolling();
      if (autoBannerEl) autoBannerEl.hidden = true;
    }
  }

  function startAutoTranslatePolling() {
    pollAutoTranslateStatus();
    if (autoTranslatePollTimer === null) {
      autoTranslatePollTimer = window.setInterval(pollAutoTranslateStatus, 3500);
    }
  }

  function filteredAnnouncements() {
    const q = state.query.trim().toLowerCase();
    return state.announcements.filter((item) => {
      if (state.topic !== "all") {
        const topics = Array.isArray(item.topics) ? item.topics : [];
        if (!topics.includes(state.topic)) return false;
      }
      if (!q) return true;
      const haystack = [
        item.title,
        item.original_title,
        item.source,
        ...(Array.isArray(item.topic_labels) ? item.topic_labels : []),
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return haystack.includes(q);
    });
  }

  function renderAnnouncements() {
    const visible = filteredAnnouncements();
    countEl.textContent = String(visible.length);
    listEl.replaceChildren();

    if (!visible.length) {
      const empty = document.createElement("li");
      empty.className = "empty-state";
      empty.textContent = "ရွေးချယ်ထားသော အမျိုးအစား/ရှာဖွေမှုနှင့် ကိုက်ညီသည့် ကျောင်းကြေငြာချက် မတွေ့ပါ။";
      listEl.appendChild(empty);
      return;
    }

    visible.forEach((item, index) => {
      const li = document.createElement("li");
      li.className = "news-card";

      const num = document.createElement("span");
      num.className = "news-number";
      num.textContent = String(index + 1).padStart(2, "0");

      const body = document.createElement("div");

      const meta = document.createElement("div");
      meta.className = "news-meta";

      const labels = Array.isArray(item.topic_labels) ? item.topic_labels : [];
      labels.forEach((label) => {
        const tag = document.createElement("span");
        tag.className = "news-category";
        tag.textContent = label;
        meta.appendChild(tag);
      });

      if (item.source) {
        const src = document.createElement("span");
        src.textContent = item.source;
        meta.appendChild(src);
      }

      if (item.date) {
        const dateEl = document.createElement("span");
        dateEl.textContent = item.date;
        meta.appendChild(dateEl);
      }

      const title = document.createElement("h3");
      title.className = "news-title";
      title.textContent = item.title || item.original_title || "ခေါင်းစဉ်မရှိ";

      body.appendChild(meta);
      body.appendChild(title);

      if (item.original_title && item.original_title !== item.title) {
        const orig = document.createElement("p");
        orig.className = "translation-note";
        orig.textContent = `မူရင်း: ${item.original_title}`;
        body.appendChild(orig);
      }

      if (item.translation_error) {
        const errNote = document.createElement("p");
        errNote.className = "translation-note";
        errNote.textContent = item.translation_error;
        body.appendChild(errNote);
      }

      const actions = document.createElement("div");
      actions.className = "news-actions";

      const readerBox = document.createElement("div");
      readerBox.className = "page-reader";
      readerBox.hidden = true;

      const translateBtn = document.createElement("button");
      translateBtn.type = "button";
      translateBtn.className = "translate-button";
      translateBtn.textContent = item.has_saved_page
        ? "သိမ်းထားပြီးသား အပြည့်အစုံ ဖတ်ရန်"
        : "မြန်မာဘာသာပြန် ဖတ်ရန်";

      let loadedFullPage = false;
      translateBtn.addEventListener("click", async () => {
        if (loadedFullPage) {
          readerBox.hidden = !readerBox.hidden;
          translateBtn.textContent = readerBox.hidden
            ? "သိမ်းထားပြီးသား အပြည့်အစုံ ဖတ်ရန်"
            : "စာမျက်နှာအပြည့် ပိတ်မည်";
          return;
        }
        translateBtn.disabled = true;
        translateBtn.classList.add("is-translating");
        translateBtn.replaceChildren(createSpinner(), document.createTextNode("ဖတ်ယူနေပါသည်…"));
        readerBox.hidden = false;
        readerBox.replaceChildren(
          createTranslationLoader("သိမ်းဆည်းထားသော မြန်မာဘာသာပြန်ကို ဖတ်ယူနေပါသည်…")
        );
        try {
          const resp = await fetch("/api/news/translate-page", {
            method: "POST",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({
              url: item.url,
              title: item.original_title || item.title,
              kind: "school",
              source: item.source || "",
              category:
                Array.isArray(item.topics) && item.topics.length
                  ? `school:${item.topics[0]}`
                  : "school:general",
              published_at: item.date || "",
            }),
          });
          const data = await resp.json();
          if (!resp.ok) {
            throw new Error(data.detail || `HTTP ${resp.status}`);
          }
          if (data.translated === false || !(Array.isArray(data.paragraphs) && data.paragraphs.length)) {
            readerBox.replaceChildren();
            const noticeEl = document.createElement("p");
            noticeEl.className = "translation-note";
            noticeEl.textContent = `${data.detail || "ဤသတင်းကို မြန်မာဘာသာ မပြန်ရသေးပါ။"} — မူရင်းလင့်ခ်တွင် တိုက်ရိုက်ဖတ်နိုင်ပါသည်။`;
            readerBox.appendChild(noticeEl);
            translateBtn.classList.remove("is-translating");
            translateBtn.textContent = "မြန်မာဘာသာပြန် ဖတ်ရန်";
            return;
          }
          readerBox.replaceChildren();
          const metaLine = document.createElement("div");
          metaLine.className = "page-reader-meta";
          metaLine.textContent = data.cached
            ? "သိမ်းဆည်းထားပြီးသား ဘာသာပြန်အပြည့်အစုံ"
            : "ဘာသာပြန်ပြီး Database ထဲ သိမ်းဆည်းပြီးပါပြီ";
          readerBox.appendChild(metaLine);
          (data.paragraphs || []).forEach((text) => {
            const p = document.createElement("p");
            p.className = "page-reader-paragraph";
            p.textContent = text;
            readerBox.appendChild(p);
          });
          item.has_saved_page = true;
          loadedFullPage = true;
          translateBtn.classList.remove("is-translating");
          translateBtn.textContent = "စာမျက်နှာအပြည့် ပိတ်မည်";
        } catch (err) {
          readerBox.replaceChildren();
          const errEl = document.createElement("p");
          errEl.className = "page-reader-status";
          errEl.textContent = err instanceof Error ? err.message : "ဘာသာပြန်၍မရသေးပါ။";
          readerBox.appendChild(errEl);
          translateBtn.classList.remove("is-translating");
          translateBtn.textContent = "မြန်မာဘာသာပြန် ဖတ်ရန်";
        } finally {
          translateBtn.disabled = false;
        }
      });

      actions.appendChild(translateBtn);

      if (item.url) {
        const link = document.createElement("a");
        link.className = "news-link";
        link.href = item.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "မူရင်းကြေငြာချက် ဖွင့်ကြည့်ရန် ↗";
        actions.appendChild(link);
      }

      body.appendChild(actions);
      body.appendChild(readerBox);

      li.appendChild(num);
      li.appendChild(body);
      listEl.appendChild(li);
    });
  }

  async function loadSchoolNews(forceRefresh = false) {
    statusEl.className = "status-message";
    statusEl.textContent = "國立臺中科技大學 ကြေငြာချက်များကို ရယူပြီး ဘာသာပြန်နေပါသည်…";
    if (refreshBtn) refreshBtn.disabled = true;
    if (!state.announcements.length || forceRefresh) {
      renderLoadingSkeletons(3);
    }
    try {
      const url = forceRefresh ? "/api/school/news?force_refresh=true" : "/api/school/news";
      const response = await fetch(url, { headers: { Accept: "application/json" } });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      state.announcements = Array.isArray(data.announcements) ? data.announcements : [];
      const errText =
        Array.isArray(data.errors) && data.errors.length ? ` (${data.errors.join(" ")})` : "";
      statusEl.textContent = state.announcements.length
        ? `${data.provider || "NUTC"} မှ ကျောင်းကြေငြာချက် ${state.announcements.length} ပုဒ် ရရှိထားပါသည်။${errText}`
        : `ကျောင်းကြေငြာချက် မတွေ့သေးပါ။${errText}`;
      renderAnnouncements();
      if (data.auto_translate && data.auto_translate.active) {
        startAutoTranslatePolling();
      } else {
        pollAutoTranslateStatus();
      }
    } catch {
      statusEl.className = "status-message error";
      statusEl.textContent = "ကျောင်းကြေငြာချက်များကို ရယူ၍မရသေးပါ။ အပေါ်ရှိ တရားဝင် Website / Facebook လင့်ခ်မှ တိုက်ရိုက်ကြည့်နိုင်ပါသည်။";
    } finally {
      if (refreshBtn) refreshBtn.disabled = false;
    }
  }

  filterButtons.forEach((button) => {
    button.addEventListener("click", () => {
      state.topic = button.dataset.topic || "all";
      filterButtons.forEach((btn) => {
        const active = btn === button;
        btn.classList.toggle("active", active);
        btn.setAttribute("aria-pressed", String(active));
      });
      renderAnnouncements();
    });
  });

  if (searchEl) {
    searchEl.addEventListener("input", (event) => {
      state.query = event.target.value || "";
      renderAnnouncements();
    });
  }

  if (refreshBtn) {
    refreshBtn.addEventListener("click", () => {
      loadSchoolNews(true);
    });
  }

  loadSchoolNews(false);
})();
