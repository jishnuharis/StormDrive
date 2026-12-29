  // ---- tabs ----
  const pref = (key, value) => {
    try {
      if (value === undefined) return localStorage.getItem(key);
      localStorage.setItem(key, value);
    } catch (e) { /* storage unavailable */ }
    return null;
  };
  // Accent colour: a preset or any custom colour, stored as a hex value.
  const DEFAULT_ACCENT = "#22d3ee";
  const ACCENT_PRESETS = [
    ["Cyan", "#22d3ee"], ["Lime", "#a3e635"], ["Blue", "#3b82f6"], ["Violet", "#8b5cf6"],
    ["Orange", "#f97316"], ["Pink", "#ec4899"], ["Green", "#22c55e"],
  ];
  const OLD_ACCENTS = { default: DEFAULT_ACCENT, blue: "#3b82f6", orange: "#f97316", pink: "#ec4899" };
  function accentValue(stored) {
    if (/^#[0-9a-f]{6}$/i.test(stored || "")) return stored.toLowerCase();
    return OLD_ACCENTS[stored] || DEFAULT_ACCENT;  // values saved by the earlier four-option setting
  }
  const channels = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
  const luminance = (hex) => channels(hex).map((v) => v / 255)
    .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
    .reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);
  const contrast = (a, b) => {
    const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
    return (hi + 0.05) / (lo + 0.05);
  };
  const mix = (a, b, t) => "#" + channels(a)
    .map((v, i) => Math.round(v + (channels(b)[i] - v) * t).toString(16).padStart(2, "0")).join("");
  function applyAccent(stored) {
    const hex = accentValue(stored);
    const style = document.documentElement.style;
    style.setProperty("--accent", hex);
    // Text on the accent: whichever of dark or white contrasts more.
    style.setProperty("--ink", contrast(hex, "#0b0d10") >= contrast(hex, "#ffffff") ? "#0b0d10" : "#ffffff");
    // Accent used as text: blended towards the theme's text colour until it reads on a card.
    const paint = (name) => {
      const probe = h("i", { style: `color:var(${name})` });
      document.body.append(probe);
      const rgb = getComputedStyle(probe).color.match(/[\d.]+/g).slice(0, 3).map(Number);
      probe.remove();
      return "#" + rgb.map((v) => Math.round(v).toString(16).padStart(2, "0")).join("");
    };
    const card = paint("--card"), fg = paint("--fg");
    let text = hex;
    for (let k = 1; k <= 10 && contrast(text, card) < 4.5; k++) text = mix(hex, fg, k / 10);
    style.setProperty("--accent-text", text);
  }
  let settingsSync = null;  // refreshes the open settings page's controls, when it is open
  function setAccent(hex) {
    pref("accent", accentValue(hex));
    applyAccent(hex);
    settingsSync?.();
  }
  function applyPrefs() {
    document.documentElement.dataset.theme = pref("theme") || "dark";
    document.documentElement.dataset.view = pref("view") || "list";
    ["text", "contrast", "motion", "ext", "sizes", "imgbg"].forEach((k) => { document.documentElement.dataset[k] = pref(k) || "default"; });
    applyAccent(pref("accent"));
  }
  document.querySelectorAll("#tabs button").forEach((b) => b.prepend(icon(b.dataset.tab === "more" ? "gear" : b.dataset.tab)));
  $("upload-btn").replaceChildren(icon("upload", 26));
  $("upload-btn").setAttribute("aria-label", "Upload");
  const button = (text, click) => h("button", { text, on: { click } });
  // Empty and error states share one look, so a blank list always says what to do next.
  function emptyState(title, text, action, error = false) {
    return h("div", { className: "empty" + (error ? " error" : "") }, icon(error ? "cloud" : "folder", 28),
      h("b", { text: title }), h("small", { text }), ...(action ? [action] : []));
  }
  const section = (title, items, cls) => [h("h3", { text: title }),
    items.length ? h("div", { className: cls }, ...items) : emptyState("Nothing here yet", "Files and folders you add will show up here.")];
  const openFolder = async (path) => { showTab("files"); await loadFolder(path); };
  const folderButtons = (paths) => paths.map((p) => folderTile(p.replace(/^Root\//, ""), "Folder", () => openFolder(p)));
  const cards = (files, selectable) => files.map((f) => fileCard(f, selectable));

  let recentLimit = 60;
  let recentView = "all";
  const UPLOAD_STATUS = { stored: "Stored", duplicate: "Duplicate", failed: "Failed" };
  const uploadRow = (u) => h("div", { className: "field upload-row" },
    h("div", { className: "label" },
      h("span", { className: "one", text: u.name }),
      h("span", { className: "one hint", text: `${(u.folder || "Root").replace(/^Root\/?/, "") || "Root"} · ${fmtSize(u.size) || "0 B"}` }),
      h("span", { className: "hint", text: `${UPLOAD_STATUS[u.status] || u.status} · ${new Date(u.at).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}` }),
      u.note ? h("span", { className: "hint", text: u.note }) : ""));
  const recentSwitch = () => h("div", { className: "segment wide" },
    ...[["all", "All"], ["accessed", "Accessed"], ["uploads", "Uploads"]].map(([v, text]) => h("button", {
      text, className: recentView === v ? "on" : "", "aria-pressed": String(recentView === v),
      on: { click: () => { recentView = v; showTab("recent"); } } })));
  let savedView = "favs";

  async function openLargest() {
    try {
      const { folders } = await (await api("/api/largest-folders")).json();
      openSheet("Largest folders (known sizes)", folders.length
        ? folders.map((f) => h("div", { className: "info", text: `${f.path.replace(/^Root\//, "")} · ${fmtSize(f.size) || "0 B"}` }))
        : [h("div", { className: "info", text: "No folders yet." })]);
    } catch (e) { showError(e); }
  }

  async function download(id) {
    try {
      const { url } = await postJson("/api/stream-token", { id, download: true });
      // No pre-check: opening the link uses it up. The server checks the file before issuing it.
      window.Telegram.WebApp.openLink(location.origin + url);
      remember(id);
    } catch (e) { showError(e); }
  }

  // Download history lives on this device only.
  function downloadLog() {
    try { return JSON.parse(localStorage.getItem("downloads")) || []; } catch (e) { return []; }
  }
  async function remember(id) {
    try {
      const { name } = await (await api(`/api/file/${id}`)).json();
      const list = [{ id, name, at: Date.now() }, ...downloadLog().filter((d) => d.id !== id)].slice(0, 30);
      localStorage.setItem("downloads", JSON.stringify(list));
    } catch (e) { /* history is optional */ }
  }
  function openDownloads() {
    const rows = downloadLog().map((d) => h("div", { className: "listrow" },
      h("div", { className: "label" }, h("div", { className: "one", text: d.name }),
        h("small", { className: "one hint", text: new Date(d.at).toLocaleString() })),
      h("button", { text: "Download again", on: { click: () => download(d.id) } })));
    if (rows.length) rows.push(h("button", { text: "Clear history", on: { click: () => {
      try { localStorage.removeItem("downloads"); } catch (e) { /* nothing to clear */ }
      openDownloads();
    } } }));
    openScreen("Download history", rows.length ? rows : [emptyState("No downloads yet", "Files you download on this device are listed here.")]);
  }

  // Pull down from the very top to refresh.
  function pullToRefresh() {
    let start = null;
    const tg = window.Telegram.WebApp;
    if (tg.disableVerticalSwipes) tg.disableVerticalSwipes();
    document.addEventListener("touchstart", (e) => {
      const free = window.scrollY <= 0 && e.touches.length === 1 && !state.selecting
        && !e.target.closest("#sheet, #picker, #screen, #tabs, #chips, video, audio, input, select");
      start = free ? [e.touches[0].clientX, e.touches[0].clientY] : null;
    }, { passive: true });
    document.addEventListener("touchend", (e) => {
      if (!start || !$("sheet").hidden || !$("picker").hidden || !$("screen").hidden) return;
      const dx = e.changedTouches[0].clientX - start[0];
      const dy = e.changedTouches[0].clientY - start[1];
      start = null;
      if (dy < 90 || Math.abs(dx) > dy / 2) return;
      if (state.tab === "files") reload(); else showTab(state.tab);
    });
  }

  // PDF.js is loaded only when a PDF is first opened.
  async function showPdf(id, name, kept = null) {  // kept: an offline copy, so nothing is fetched
    try {
      setStatus("Opening PDF...");
      let source = kept;
      if (!source) {
        const { url } = await postJson("/api/stream-token", { id });
        source = await fetch(url);
        if (!source.ok) throw new Error((await source.json().catch(() => ({}))).error || "Could not open this PDF.");
      }
      const lib = await import("/pdf.min.mjs");
      lib.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
      const doc = await lib.getDocument({ data: await source.arrayBuffer(), isEvalSupported: false }).promise;
      const canvas = h("canvas", { className: "pdf-page" });
      const label = h("span", {});
      let page = Math.min(Number(pref(`pdf:${id}`)) || 1, doc.numPages), zoom = 1, task = null;
      const draw = async () => {
        task?.cancel();
        const sheet = await doc.getPage(page);
        const fit = canvas.parentNode.clientWidth / sheet.getViewport({ scale: 1 }).width;
        const view = sheet.getViewport({ scale: fit * zoom * (window.devicePixelRatio || 1) });
        canvas.width = view.width;
        canvas.height = view.height;
        canvas.style.width = `${zoom * 100}%`;
        label.textContent = `${page} / ${doc.numPages}`;
        pref(`pdf:${id}`, String(page));
        task = sheet.render({ canvasContext: canvas.getContext("2d"), viewport: view });
        await task.promise.catch(() => {}); // a newer draw cancels this one
      };
      const button = (text, aria, run) => h("button", { text, "aria-label": aria, on: { click: () => { run(); draw(); } } });
      openSheet(name, [h("div", { className: "pdf-stage" }, canvas),
        h("div", { className: "pager" },
          button("‹", "Previous page", () => { page = Math.max(1, page - 1); }), label,
          button("›", "Next page", () => { page = Math.min(doc.numPages, page + 1); }),
          button("−", "Zoom out", () => { zoom = Math.max(1, zoom - 0.5); }),
          button("Fit", "Fit width", () => { zoom = 1; }),
          button("+", "Zoom in", () => { zoom = Math.min(3, zoom + 0.5); })),
        ...(kept ? [] : [h("button", { text: "Download", on: { click: () => download(id) } })])]);
      setStatus("");
      await draw();
    } catch (e) { showError(e); }
  }

  async function openActivity(kind, up = null) {
    try {
      const data = await (await api("/api/activity")).json();
      const info = (text) => h("div", { className: "info", text });
      const rows = {
        opened: () => (data.opened.length ? [h("div", { className: "grid" }, ...cards(data.opened, false))] : []),
        ended: () => data.ended.map((s) => info(`${s.label} · revoked, used or replaced ${s.at.slice(0, 10)}`)),
        expired: () => data.expired.map((s) => info(`${s.label} · expired ${s.at.slice(0, 10)}`)),
        backups: () => data.backups.filter((b) => b.age).map((b) => info(`${b.status} · ${b.age}`)),
      }[kind]();
      const title = { opened: "Recently opened", ended: "Revoked share links", expired: "Expired share links", backups: "Latest backups" }[kind];
      openScreen(title, rows.length ? rows : [emptyState("Nothing here yet", "Activity shows up here as you use the drive.")], { up });
    } catch (e) { showError(e); }
  }

  const tabTitle = (tab) => (tab === "more" ? "Settings" : tab[0].toUpperCase() + tab.slice(1));

  // Each page keeps its own scroll height (Recent and Saved: one per sub-view).
  const scrollAt = new Map();
  let shownKey = null, settled = false;  // settled: the page named by shownKey is on screen
  const viewKey = (tab) => (tab === "recent" ? `recent:${recentView}` : tab === "saved" ? `saved:${savedView}` : tab);
  function leavePage(key) {
    if (key === shownKey) return;
    if (settled) scrollAt.set(shownKey, window.scrollY);
    shownKey = key;
    settled = false;
  }
  function arrivePage() {
    if (settled) return;  // a reload of the same page stays where it is
    window.scrollTo({ top: scrollAt.get(shownKey) || 0, behavior: "instant" });
    settled = true;
  }

  // A sliding highlight behind the current tab's icon.
  const tabPill = h("span", { className: "tab-pill", "aria-hidden": "true" });
  $("tabs").prepend(tabPill);
  function placePill() {
    const mark = document.querySelector("#tabs button.on .ico");
    if (!mark || !mark.offsetWidth) return;
    const box = mark.getBoundingClientRect(), nav = $("tabs").getBoundingClientRect();
    tabPill.style.width = `${mark.offsetWidth}px`;
    tabPill.style.height = `${mark.offsetHeight}px`;
    // Measured from the bar, without the pressed button's shrink.
    const button = mark.closest("button");
    const x = button.offsetLeft + (button.offsetWidth - mark.offsetWidth) / 2;
    const y = button.offsetTop + (box.top - button.getBoundingClientRect().top);
    if (nav.width) tabPill.style.transform = `translate(${x}px, ${Math.round(y)}px)`;
  }
  new ResizeObserver(placePill).observe($("tabs"));

  function fadeIn(node) {
    node.classList.remove("page-in");
    void node.offsetWidth;  // restart the animation
    node.classList.add("page-in");
  }

  // Placeholders shaped like the page that is loading.
  function skeletonPage(tab) {
    const block = (cls, n) => h("div", { className: cls }, ...skeletons(n, cls === "folders" ? "sk-tile" : "sk-row"));
    if (tab === "home") return [...skeletons(1, "sk-title"), ...skeletons(1, "sk-hero"), block("folders", 2), block("grid", 3)];
    return [h("h2", { className: "page-title", text: tabTitle(tab) }), ...skeletons(1, "sk-bar"), block("grid", 6)];
  }

  async function fetchPage(tab) {
    const get = async (url) => (await api(url)).json();
    const view = tab === "recent" ? recentView : "";
    // The offline list lives on this device, so it needs no connection.
    if (tab === "saved" && savedView === "offline") {
      offlineSyncSoon();
      return { data: {}, kept: (await offlineAll()).map(({ blob, ...entry }) => entry) };
    }
    const data = await get("/api/" + tab + (tab === "recent" ? "?limit=" + recentLimit : ""));
    if (tab === "home") return { data, stats: await get("/api/storage") };
    if (view === "accessed") return { data, act: await get("/api/activity") };
    if (view === "uploads") return { data, log: await get("/api/upload-log") };
    return { data };
  }

  function paintPage(tab, { data: saved, stats, act, log, kept }) {
    const view = $("view");
    const data = { ...saved, files: [...(saved.files || [])] };  // sorting must not change the saved copy
    // A background refresh keeps what was typed into this list's search.
    const typed = view.dataset.key === viewKey(tab) ? [...view.querySelectorAll(":scope > .row > *")].map((el) => el.value) : [];
    const pageTitle = () => h("h2", { className: "page-title", text: tabTitle(tab) });
    const out = [];
    if (tab !== "home") data.files.sort(SORTERS[listSort]);
    if (tab === "home") {
      const name = window.Telegram.WebApp.initDataUnsafe.user?.first_name || "";
      out.push(h("div", { className: "brand" }, h("span", { className: "brand-name", text: "StormDrive" }),
          h("button", { className: "icon-btn", "aria-label": "Settings", on: { click: () => showTab("more") } }, icon("gear", 20))),
        h("h2", { text: name ? `Hello, ${name}!` : "Hello!" }),
        h("div", { className: "info", text: "Your files, always with you." }),
        hero(stats),
        h("div", { className: "actions home-actions" },
          h("button", { className: "primary", text: "Upload", on: { click: () => { openFolder("Root"); $("upload-input").click(); } } }),
          button("New folder", async () => { await openFolder("Root"); newFolder(); })),
        ...section("Pinned folders", folderButtons(data.pins), "folders"),
        ...section("Recently used folders", folderButtons(data.folders), "folders"),
        ...section("Recent files", cards(data.files), "grid"));
    } else if (tab === "recent" && recentView === "accessed") {
      out.push(recentSwitch(), ...section("Accessed", cards(act.opened), "grid"));
    } else if (tab === "recent" && recentView === "uploads") {
      const { uploads } = log;
      const rows = uploads.length ? uploads.map(uploadRow)
        : [h("div", { className: "info", text: "No uploads yet. Files you send from here or the chat appear here." })];
      out.push(recentSwitch(), ...section("Uploads", rows, "upload-list"));
    } else if (tab === "saved") {
      const seg = h("div", { className: "segment wide", role: "tablist" },
        ...[["favs", "Favourites"], ["pins", "Pinned"], ["offline", "Offline"]].map(([v, text]) => h("button", {
          text, className: savedView === v ? "on" : "", "aria-pressed": String(savedView === v),
          on: { click: () => { savedView = v; showTab("saved"); } } })));
      out.push(seg, ...(kept ? offlineRows(kept) : savedView === "pins"
        ? section("Pinned folders", folderButtons(data.pins), "folders")
        : section("Favourites", cards(data.files), "grid")));
    } else if (listSort !== "newest" && listSort !== "oldest") {
      out.push(...section("Recently stored", cards(data.files), "grid"));
    } else {
      if (tab === "recent") out.push(recentSwitch());
      const days = new Map();
      data.files.forEach((f) => {
        const day = String(f.stored_at || "").slice(0, 10) || "Undated";
        if (!days.has(day)) days.set(day, []);
        days.get(day).push(f);
      });
      const today = new Date(Date.now() + 5.5 * 36e5);
      const dayKey = (d) => d.toISOString().slice(0, 10);
      const yesterday = new Date(today.getTime() - 864e5);
      const label = (day) => day === dayKey(today) ? "Today" : day === dayKey(yesterday) ? "Yesterday"
        : day === "Undated" ? day : new Date(day + "T00:00:00").toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
      days.forEach((list, day) => out.push(...section(label(day), cards(list), "grid")));
      if (!days.size) out.push(...section("Recently stored", [], "grid"));
      if (data.has_more && recentLimit < 600) out.push(button("Load more", () => { recentLimit += 60; showTab("recent"); }));
    }
    view.replaceChildren(...out);
    if (kept) view.prepend(pageTitle());  // no list search or sort: these are not file cards
    else if (tab !== "home") {
      const tools = listTools(view);
      view.prepend(pageTitle(), tools);
      if (typed.length && (typed[0] || typed[1] !== "all")) {
        const [q, type] = tools.children;
        q.value = typed[0];
        type.value = typed[1];
        q.dispatchEvent(new Event("input"));
      }
    }
    view.dataset.key = viewKey(tab);
  }

  let pageSeq = 0;  // newest tab request wins
  async function showTab(tab) {
    const seq = ++pageSeq;
    const key = viewKey(tab);
    const switching = key !== shownKey || !settled;
    const newTab = tab !== state.tab;
    leavePage(key);
    if (newTab) { endSelecting(); refreshCards(); }
    state.tab = tab;
    const title = tabTitle(tab);
    document.title = tab === "home" ? "StormDrive" : `${title} · StormDrive`;
    const files = tab === "files";
    document.querySelector("header").hidden = !files;
    $("files-main").hidden = !files;
    $("view").hidden = files;
    document.querySelectorAll("#tabs button").forEach((b) => {
      b.classList.toggle("on", b.dataset.tab === tab);
      if (b.dataset.tab === tab) b.setAttribute("aria-current", "page");
      else b.removeAttribute("aria-current");
    });
    placePill();
    syncBack();
    if (files) {
      if (newTab) fadeIn($("files-main"));
      return arrivePage();
    }
    const view = $("view");
    if (switching) fadeIn(view);
    if (tab === "more") {
      view.replaceChildren(h("h2", { className: "page-title", text: title }), ...moreView());
      view.dataset.key = key;
      return arrivePage();
    }
    // On a switch, the last page never stays behind: show the saved copy or a skeleton now.
    const saved = switching ? pageCache.get(key) : null;
    if (saved) {
      paintPage(tab, saved.page);
      arrivePage();
    } else if (switching) {
      view.replaceChildren(...skeletonPage(tab));
      view.dataset.key = "";
      window.scrollTo({ top: 0, behavior: "instant" });
    }
    try {
      const page = await fetchPage(tab);
      if (seq !== pageSeq) return;
      const json = JSON.stringify(page);
      if (!saved || saved.json !== json) paintPage(tab, page);
      pageCache.set(key, { page, json });  // only a reply that drew properly is kept
      arrivePage();
    } catch (e) {
      if (seq !== pageSeq) return;
      if (saved) return toast(e.message || "Could not refresh.", "Try again", () => showTab(tab));
      const offline = !navigator.onLine || /fetch|network/i.test(e.message || "");
      view.dataset.key = "";
      view.replaceChildren(offline
        ? emptyState("No internet connection", "Check your connection and try again.", button("Retry", () => showTab(tab)), true)
        : emptyState("Could not load this", e.message || "Something went wrong.", button("Try again", () => showTab(tab)), true));
      if (offline) view.append(h("div", { className: "actions" }, button("Open offline files", () => { savedView = "offline"; showTab("saved"); })));
    }
  }

  let listSort = "newest";
  const SORTERS = {
    newest: (a, b) => String(b.stored_at).localeCompare(String(a.stored_at)),
    oldest: (a, b) => String(a.stored_at).localeCompare(String(b.stored_at)),
    name: (a, b) => a.name.localeCompare(b.name),
    modified: (a, b) => String(b.modified_at).localeCompare(String(a.modified_at)),
    type: (a, b) => a.type.localeCompare(b.type) || a.name.localeCompare(b.name),
    largest: (a, b) => (b.size || 0) - (a.size || 0),
    smallest: (a, b) => (a.size || Infinity) - (b.size || Infinity),
  };

  function listTools(view) {
    const q = h("input", { type: "search", placeholder: "Search this list", "aria-label": "Search this list" });
    const type = h("select", { "aria-label": "File type" }, ...["all", "photo", "video", "document", "audio", "other"].map((v) => h("option", { value: v, text: v[0].toUpperCase() + v.slice(1) })));
    const sort = h("select", { "aria-label": "Sort by" }, ...["newest", "oldest", "name", "type", "modified", "largest", "smallest"].map((v) => h("option", { value: v, text: v[0].toUpperCase() + v.slice(1) })));
    const cardsNow = [...view.querySelectorAll(".file")];
    const name = (c) => c.querySelector(".meta").textContent.toLowerCase();
    const apply = () => cardsNow.forEach((c) => {
      const kind = c.querySelector(".thumb").dataset.type || "";
      const groups = { photo: ["photo", "image"], video: ["video"], document: ["document", "code"], audio: ["audio", "voice", "music"] };
      const match = type.value === "all" || (type.value === "other" ? !Object.values(groups).flat().includes(kind) : groups[type.value].includes(kind));
      c.hidden = !name(c).includes(q.value.trim().toLowerCase()) || !match;
    });
    q.addEventListener("input", apply);
    type.addEventListener("change", apply);
    sort.value = listSort;
    sort.addEventListener("change", () => { listSort = sort.value; showTab(state.tab); });
    return h("div", { className: "row" }, q, type, sort);
  }

  async function openFolders() {
    try {
      const { folders } = await (await api("/api/folders")).json();
      openSheet("All folders", [h("div", { className: "folders" }, ...folderButtons(folders).map((b) => {
        b.addEventListener("click", closeSheet);
        return b;
      }))]);
    } catch (e) { showError(e); }
  }

  // A menu row with its icon; the chevron comes from the .menu styles.
  const menuRow = (glyph, text, click) => h("button", { on: { click } }, icon(glyph, 20), h("span", { text }));
  let profileCounts = null;
  let photoUrl = null;  // the owner's Telegram photo, fetched once
  function profileCard(who, username) {
    const avatar = h("button", { className: "avatar", "aria-label": "View profile photo", text: who.charAt(0).toUpperCase() });
    const showPhoto = () => {
      if (!photoUrl) return;
      avatar.replaceChildren(h("img", { src: photoUrl, alt: "" }));
      avatar.onclick = () => openScreen("Profile photo", [h("div", { className: "stage screen-stage" },
        h("img", { className: "preview", src: photoUrl, alt: `Profile photo of ${who}` }))]);
    };
    if (photoUrl) showPhoto();
    else api("/api/me/photo").then((r) => r.blob()).then((b) => { photoUrl = URL.createObjectURL(b); showPhoto(); })
      .catch(() => { /* no photo: the initial stays */ });
    const stats = h("div", { className: "stats" });
    const fill = (d) => stats.replaceChildren(...[[d.count || 0, "Files"], [d.folder_count || 0, "Folders"], [fmtSize(d.size) || "0 B", "Stored"]]
        .map(([value, label]) => h("div", {}, h("b", { text: String(value) }), h("small", { text: label }))));
    if (profileCounts) fill(profileCounts);  // the last counts, while fresh ones load
    api("/api/home").then((r) => r.json()).then((d) => { profileCounts = d; fill(d); }).catch(() => { /* the counts are optional */ });
    return h("div", { className: "profile" }, avatar, h("b", { text: who }),
      h("small", { text: username ? "@" + username : "Your personal cloud drive" }), stats);
  }

