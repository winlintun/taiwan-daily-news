(() => {
  const CATEGORY_LABELS = {
    technology: "နည်းပညာ",
    media: "မီဒီယာ",
    government: "အစိုးရ",
    music: "ဂီတ",
    ai: "AI ဉာဏ်ရည်တု",
    cybersecurity: "ဆိုက်ဘာလုံခြုံရေး",
    student: "ကျောင်းသား",
  };

  const state = {
    posts: [],
    query: "",
  };

  const listEl = document.getElementById("translated-list");
  const statusEl = document.getElementById("archive-status");
  const countEl = document.getElementById("post-count");
  const searchEl = document.getElementById("search-input");
  const reloadBtn = document.getElementById("reload-translated-button");

  function formatTaipeiTime(isoValue) {
    if (!isoValue) return "";
    const parsed = new Date(isoValue);
    if (Number.isNaN(parsed.getTime())) return isoValue;
    try {
      return new Intl.DateTimeFormat("my-MM", {
        timeZone: "Asia/Taipei",
        year: "numeric",
        month: "short",
        day: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }).format(parsed);
    } catch {
      return parsed.toISOString().slice(0, 16).replace("T", " ");
    }
  }

  function filteredPosts() {
    const q = state.query.trim().toLowerCase();
    if (!q) return state.posts;
    return state.posts.filter((post) => {
      const haystack = [
        post.title,
        post.original_title,
        post.summary,
        post.source,
        post.category,
        post.translated_content,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase();
      return haystack.includes(q);
    });
  }

  function renderPosts() {
    const visible = filteredPosts();
    countEl.textContent = String(visible.length);
    listEl.replaceChildren();

    if (!visible.length) {
      const empty = document.createElement("li");
      empty.className = "empty-state";
      empty.textContent = state.query.trim()
        ? "ရှာဖွေထားသော စကားလုံးနှင့် ကိုက်ညီသည့် သတင်း မတွေ့ပါ။"
        : "သိမ်းဆည်းထားသော ဘာသာပြန်သတင်း မရှိသေးပါ။";
      listEl.appendChild(empty);
      return;
    }

    visible.forEach((post, index) => {
      const item = document.createElement("li");
      item.className = "news-card";

      const num = document.createElement("span");
      num.className = "news-number";
      num.textContent = String(index + 1).padStart(2, "0");

      const body = document.createElement("div");

      const meta = document.createElement("div");
      meta.className = "news-meta";

      if (post.category) {
        const cat = document.createElement("span");
        cat.className = "news-category";
        cat.textContent = CATEGORY_LABELS[post.category] || post.category;
        meta.appendChild(cat);
      }

      if (post.source) {
        const src = document.createElement("span");
        src.textContent = post.source;
        meta.appendChild(src);
      }

      const timeStr = formatTaipeiTime(post.published_at || post.translated_at || post.fetched_at);
      if (timeStr) {
        const timeEl = document.createElement("span");
        timeEl.textContent = timeStr;
        meta.appendChild(timeEl);
      }

      if (post.translator_model) {
        const modelEl = document.createElement("span");
        modelEl.textContent = `Model: ${post.translator_model}`;
        meta.appendChild(modelEl);
      }

      const title = document.createElement("h3");
      title.className = "news-title";
      title.textContent = post.title || post.original_title || "ခေါင်းစဉ်မရှိ";

      body.appendChild(meta);
      body.appendChild(title);

      if (post.summary) {
        const summary = document.createElement("p");
        summary.className = "news-summary";
        summary.textContent = post.summary;
        body.appendChild(summary);
      }

      if (post.original_title && post.original_title !== post.title) {
        const origTitle = document.createElement("p");
        origTitle.className = "translation-note";
        origTitle.textContent = `မူရင်းခေါင်းစဉ်: ${post.original_title}`;
        body.appendChild(origTitle);
      }

      const actions = document.createElement("div");
      actions.className = "news-actions";

      let readerBox = null;
      let originalBox = null;

      if (post.has_full_page && Array.isArray(post.paragraphs) && post.paragraphs.length) {
        const toggleFullBtn = document.createElement("button");
        toggleFullBtn.type = "button";
        toggleFullBtn.className = "translate-button";
        toggleFullBtn.textContent = "အပြည့်အစုံ ဖတ်မည်";

        readerBox = document.createElement("div");
        readerBox.className = "page-reader";
        readerBox.hidden = true;

        const readerMeta = document.createElement("div");
        readerMeta.className = "page-reader-meta";
        readerMeta.textContent = post.translator_model
          ? `သိမ်းဆည်းထားပြီးသား ဘာသာပြန်အပြည့်အစုံ (${post.translator_model})`
          : "သိမ်းဆည်းထားပြီးသား ဘာသာပြန်အပြည့်အစုံ";
        readerBox.appendChild(readerMeta);

        post.paragraphs.forEach((paragraph) => {
          const p = document.createElement("p");
          p.className = "page-reader-paragraph";
          p.textContent = paragraph;
          readerBox.appendChild(p);
        });

        toggleFullBtn.addEventListener("click", () => {
          readerBox.hidden = !readerBox.hidden;
          toggleFullBtn.textContent = readerBox.hidden ? "အပြည့်အစုံ ဖတ်မည်" : "အပြည့်အစုံ ပိတ်မည်";
        });

        actions.appendChild(toggleFullBtn);

        if (post.original_content) {
          const toggleOrigBtn = document.createElement("button");
          toggleOrigBtn.type = "button";
          toggleOrigBtn.className = "read-button";
          toggleOrigBtn.textContent = "မူရင်းတရုတ်စာ ကြည့်မည်";

          originalBox = document.createElement("div");
          originalBox.className = "original-content-box";
          originalBox.hidden = true;

          post.original_content
            .split("\n\n")
            .filter((part) => part.trim())
            .forEach((part) => {
              const p = document.createElement("p");
              p.className = "page-reader-paragraph";
              p.textContent = part;
              originalBox.appendChild(p);
            });

          toggleOrigBtn.addEventListener("click", () => {
            originalBox.hidden = !originalBox.hidden;
            toggleOrigBtn.textContent = originalBox.hidden
              ? "မူရင်းတရုတ်စာ ကြည့်မည်"
              : "မူရင်းတရုတ်စာ ပိတ်မည်";
          });

          actions.appendChild(toggleOrigBtn);
        }
      }

      if (post.url) {
        const link = document.createElement("a");
        link.className = "news-link";
        link.href = post.url;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        link.textContent = "မူရင်းသတင်း ဖွင့်ကြည့်ရန် ↗";
        actions.appendChild(link);
      }

      body.appendChild(actions);
      if (readerBox) body.appendChild(readerBox);
      if (originalBox) body.appendChild(originalBox);

      item.appendChild(num);
      item.appendChild(body);
      listEl.appendChild(item);
    });
  }

  function renderLoadingSkeletons(count = 3) {
    listEl.replaceChildren();
    for (let index = 0; index < count; index += 1) {
      const card = document.createElement("li");
      card.className = "skeleton-card";
      const loader = document.createElement("div");
      loader.className = "translation-loader";
      const header = document.createElement("div");
      header.className = "translation-loader-header";
      const spinner = document.createElement("span");
      spinner.className = "translate-spinner";
      spinner.setAttribute("aria-hidden", "true");
      const text = document.createElement("p");
      text.className = "page-reader-status";
      text.textContent = "ဘာသာပြန်အပြည့်အစုံ ပြီးစီးထားသော သတင်းများကို ဖတ်ယူနေပါသည်…";
      header.append(spinner, text);
      const lines = document.createElement("div");
      lines.className = "skeleton-lines";
      lines.setAttribute("aria-hidden", "true");
      ["skeleton-line", "skeleton-line medium", "skeleton-line short"].forEach((cls) => {
        const bar = document.createElement("div");
        bar.className = cls;
        lines.appendChild(bar);
      });
      loader.append(header, lines);
      card.appendChild(loader);
      listEl.appendChild(card);
    }
  }

  async function loadTranslatedPosts() {
    statusEl.className = "status-message";
    statusEl.textContent = "သိမ်းဆည်းထားသော သတင်းများကို ဖတ်ယူနေပါသည်…";
    if (reloadBtn) reloadBtn.disabled = true;
    renderLoadingSkeletons(3);
    try {
      const response = await fetch("/api/news/translated?limit=20", {
        headers: { Accept: "application/json" },
      });
      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }
      const data = await response.json();
      state.posts = Array.isArray(data.posts) ? data.posts : [];
      statusEl.textContent = state.posts.length
        ? `Database မှ ဘာသာပြန်အပြည့်အစုံ ပြီးစီးထားသော သတင်း ${state.posts.length} ပုဒ်ကို ဖော်ပြထားပါသည်။`
        : "Database ထဲတွင် ဘာသာပြန်အပြည့်အစုံ ပြီးစီးထားသော သတင်း မရှိသေးပါ။";
      renderPosts();
    } catch {
      statusEl.className = "status-message error";
      statusEl.textContent = "ဘာသာပြန်ပြီးသတင်းများကို ဖတ်ယူ၍မရပါ။ နောက်မှ ပြန်စမ်းပါ။";
    } finally {
      if (reloadBtn) reloadBtn.disabled = false;
    }
  }

  if (searchEl) {
    searchEl.addEventListener("input", (event) => {
      state.query = event.target.value || "";
      renderPosts();
    });
  }

  if (reloadBtn) {
    reloadBtn.addEventListener("click", () => {
      loadTranslatedPosts();
    });
  }

  loadTranslatedPosts();
})();
