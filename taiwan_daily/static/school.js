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
  const filterButtons = Array.from(document.querySelectorAll("#topic-filters .filter-button"));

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
      translateBtn.textContent = "စာမျက်နှာအပြည့် ဘာသာပြန်မည်";

      let loadedFullPage = false;
      translateBtn.addEventListener("click", async () => {
        if (loadedFullPage) {
          readerBox.hidden = !readerBox.hidden;
          translateBtn.textContent = readerBox.hidden
            ? "စာမျက်နှာအပြည့် ဖတ်မည်"
            : "စာမျက်နှာအပြည့် ပိတ်မည်";
          return;
        }
        translateBtn.disabled = true;
        readerBox.hidden = false;
        readerBox.replaceChildren();
        const loading = document.createElement("p");
        loading.className = "page-reader-status";
        loading.textContent = "ကျောင်းကြေငြာချက် အပြည့်အစုံကို ဘာသာပြန်နေပါသည်…";
        readerBox.appendChild(loading);
        try {
          const resp = await fetch("/api/news/translate-page", {
            method: "POST",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify({ url: item.url, title: item.original_title || item.title }),
          });
          const data = await resp.json();
          if (!resp.ok) {
            throw new Error(data.detail || `HTTP ${resp.status}`);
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
          loadedFullPage = true;
          translateBtn.textContent = "စာမျက်နှာအပြည့် ပိတ်မည်";
        } catch (err) {
          readerBox.replaceChildren();
          const errEl = document.createElement("p");
          errEl.className = "page-reader-status";
          errEl.textContent = err instanceof Error ? err.message : "ဘာသာပြန်၍မရသေးပါ။";
          readerBox.appendChild(errEl);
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
    statusEl.textContent = "國立臺中科技大學 ကြေငြာချက်များကို ရယူနေပါသည်…";
    if (refreshBtn) refreshBtn.disabled = true;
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
