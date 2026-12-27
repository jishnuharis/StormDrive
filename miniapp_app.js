// StormDrive Mini App. Plain script: no inline code, so the page's Content-Security-Policy stays strict.
(function () {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) { tg.ready(); tg.expand(); }
  const initData = tg ? tg.initData : "";
  const SESSION_MSG = "This drive opens only for its owner, from the bot in Telegram. If it has been open for an hour, reopen it from the bot.";
  const LONG_PRESS_MS = 450;

  const state = {
    mode: "folder",      // "folder" or "search"
    path: "Root",
    query: "",
    filter: "all",
    sort: "newest",
    offset: 0,
    hasMore: false,
    selecting: false,
    picked: new Set(),
  };
  let thumbUrls = [];
  let searchTimer = null;
  let pressTimer = null;
  let suppressClick = false;

  const $ = (id) => document.getElementById(id);

  // Build an element with properties and children, without innerHTML.
  function h(tag, props, ...children) {
    const node = document.createElement(tag);
    Object.entries(props || {}).forEach(([key, value]) => {
      if (key === "text") node.textContent = value;
      else if (key === "on") Object.entries(value).forEach(([ev, fn]) => node.addEventListener(ev, fn));
      // Set styles through the CSSOM: a style attribute is refused by the page's style-src 'self' policy.
      else if (key === "style") node.style.cssText = value;
      else if (key === "value") node.value = value;
      else if (key === "checked") node.checked = !!value;
      else if (key === "className") node.className = value;
      else node.setAttribute(key, value);
    });
    children.flat().forEach((c) => { if (c != null) node.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return node;
  }

  const ICONS = {
    home: "M3 11l9-8 9 8M5 10v10h14V10", files: "M3 6h6l2 3h10v11H3z", recent: "M12 3a9 9 0 100 18 9 9 0 000-18M12 7v5l3 3",
    saved: "M6 3h12v18l-6-4-6 4z", more: "M5 12h.01M12 12h.01M19 12h.01", upload: "M12 17V5M6 11l6-6 6 6M5 20h14",
    photo: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4", video: "M3 6h13v12H3zM16 10l5-3v10l-5-3", audio: "M9 18V5l11-2v13M9 18a3 3 0 11-6 0 3 3 0 016 0M20 16a3 3 0 11-6 0 3 3 0 016 0",
    document: "M6 3h8l4 4v14H6zM14 3v5h4M9 13h6M9 17h6",
    trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13", folder: "M3 6h6l2 3h10v11H3z", chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
    link: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1",
    user: "M12 12a4 4 0 100-8 4 4 0 000 8M4 21a8 8 0 0116 0", cloud: "M7 18a5 5 0 010-10 6 6 0 0111.5 1.5A4 4 0 0118 18z",
    copy: "M9 9h11v11H9zM4 15V4h11", info: "M12 16v-5M12 8h.01M12 3a9 9 0 100 18 9 9 0 000-18",
    restore: "M4 12a8 8 0 108-8 8 8 0 00-6 2.7L4 9M4 4v5h5", forward: "M9 5l7 7-7 7", pause: "M8 5v14M16 5v14",
    mute: "M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6",
    refresh: "M4 4v6h6M20 20v-6h-6M5 15a8 8 0 0013 2M19 9a8 8 0 00-13-2", pin: "M9 4h6l-1 6 3 3H7l3-3zM12 13v8",
    sound: "M4 9h4l5-4v14l-5-4H4zM16 9a4 4 0 010 6", expand: "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5",
    gear: "M12 9a3 3 0 100 6 3 3 0 000-6zM12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1",
  };
  function svg(tag, attrs) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, v));
    return node;
  }
  function icon(name, size = 22) {
    const box = svg("svg", { viewBox: "0 0 24 24", width: size, height: size, fill: "none", stroke: "currentColor",
      "stroke-width": name === "more" ? 3 : 1.8, "stroke-linecap": "round", "stroke-linejoin": "round", "aria-hidden": "true" });
    box.style.width = box.style.height = `${size / 16}rem`;
    box.append(svg("path", { d: ICONS[name] || ICONS[{ image: "photo", voice: "audio" }[name]] || ICONS.document }));
    return h("span", { className: "ico" }, box);
  }
  const FOLDER_COLORS = ["red", "purple", "blue", "yellow", "orange", "green"];
  const FOLDER_ICONS = ["folder", "star", "photo", "audio", "document", "video"];
  function folderTile(name, detail, open, style = {}) {
    return h("button", { className: "folder" + (style.color ? " tone-" + style.color : ""), on: { click: open } },
      icon(style.icon || "folder"), h("span", { text: name }), h("small", { text: detail }));
  }
  // A ring showing what the stored bytes are made of. There is no quota, so no "percent full".
  const RING = 2 * Math.PI * 40;
  function donut(parts, total) {
    const svgNode = svg("svg", { viewBox: "0 0 100 100", class: "donut", role: "img", "aria-label": "Storage by type" });
    svgNode.append(svg("circle", { cx: 50, cy: 50, r: 40, fill: "none", stroke: "currentColor", "stroke-width": 12, class: "ring-track" }));
    let offset = 0;
    parts.forEach((t, i) => {
      const len = (RING * t.size) / total;
      svgNode.append(svg("circle", { cx: 50, cy: 50, r: 40, fill: "none", "stroke-width": 12, class: "c" + i,
        stroke: "currentColor", "stroke-dasharray": `${len} ${RING}`, "stroke-dashoffset": -offset, transform: "rotate(-90 50 50)" }));
      offset += len;
    });
    return svgNode;
  }
  function hero(stats) {
    const total = stats.types.reduce((n, t) => n + t.size, 0) || 1;
    const top = stats.types.slice(0, 3);
    const rest = total - top.reduce((n, t) => n + t.size, 0);
    if (stats.types.length > 3) top.push({ type: "everything else", size: rest });
    const legend = top.map((t, i) => h("span", { className: "legend-row" },
      h("b", { className: "c" + i, text: "●" }), h("span", { text: t.type }), h("small", { text: fmtSize(t.size) || "0 B" })));
    return h("div", { className: "hero storage-card" },
      h("div", { className: "donut-wrap" }, donut(top, total),
        h("div", { className: "donut-total" }, h("b", { text: fmtSize(stats.size) || "0 B" }), h("small", { text: "Total storage" }))),
      h("div", { className: "legend" }, ...legend));
  }

  function buzz() {
    try { if (localStorage.getItem("haptics") === "off") return; } catch (e) { /* no storage */ }
    try { tg.HapticFeedback.impactOccurred("light"); } catch (e) { /* not supported here */ }
  }

  async function api(url, options) {
    const opts = Object.assign({}, options || {});
    opts.headers = Object.assign({ "X-Init-Data": initData }, opts.headers || {});
    const res = await fetch(url, opts);
    if (res.status === 401) throw new Error(SESSION_MSG);
    if (!res.ok) {
      let message = "Request failed.";
      try { message = (await res.json()).error || message; } catch (e) { /* not JSON */ }
      throw new Error(message);
    }
    return res;
  }

  async function postJson(url, body) {
    const res = await api(url, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    });
    return res.json();
  }

  function fmtSize(n) {
    if (!n) return "";
    const units = ["B", "KB", "MB", "GB"];
    let i = 0, v = n;
    while (v >= 1024 && i < units.length - 1) { v /= 1024; i++; }
    return v.toFixed(i ? 1 : 0) + " " + units[i];
  }

  // Loading and empty states stay in the page; messages go to a toast at the bottom.
  function setStatus(text) {
    const inline = !text || /^(Loading|Nothing|Searching)/.test(text);
    if (!inline) toast(text);
    const box = $("status");
    box.textContent = inline ? text : "";
    box.hidden = !box.textContent;
    box.classList.toggle("loading", /^Loading/.test(box.textContent));
    if (box.textContent === "Nothing here yet." && state.mode === "folder") {
      box.append(h("button", { text: "Upload a file", on: { click: () => $("upload-input").click() } }));
    }
  }
  let toastTimer = 0;
  // sticky: stays until its button is pressed (used for errors).
  function toast(text, label, run, sticky = false) {
    let box = $("toast");
    if (!box) { box = h("div", { id: "toast", role: "status", "aria-live": "assertive" }); document.body.append(box); }
    clearTimeout(toastTimer);
    box.replaceChildren(h("span", { text }));
    if (label) box.append(h("button", { text: label, on: { click: () => { box.hidden = true; run(); } } }));
    box.hidden = false;
    if (!sticky) toastTimer = setTimeout(() => { box.hidden = true; }, label ? 8000 : 3500);
  }
  // The server takes at most 200 files per request.
  async function inBatches(url, ids, extra = {}) {
    const total = {};
    for (let i = 0; i < ids.length; i += 200) {
      const data = await postJson(url, { ...extra, ids: ids.slice(i, i + 200) });
      Object.entries(data).forEach(([k, v]) => { if (typeof v === "number") total[k] = (total[k] || 0) + v; });
    }
    return total;
  }
  function offerUndo(text, ids) {
    toast(text, "Undo", async () => {
      try {
        for (let i = 0; i < ids.length; i += 50) await postJson("/api/restore", { ids: ids.slice(i, i + 50) });
        reload();
      } catch (e) { showError(e); }
    });
  }

  // Errors stay on screen until the person dismisses them, so a failed action cannot be missed.
  function showError(e) {
    setStatus("");  // clear any "Loading..." left behind by the failed request
    toast(e.message || "Something went wrong.", "Dismiss", () => {}, true);
  }

  function releaseThumbs() {
    thumbUrls.forEach((u) => URL.revokeObjectURL(u));
    thumbUrls = [];
  }

  function updateBar() {
    $("bar").hidden = !state.selecting;
    $("picked").textContent = state.picked.size + " selected";
    const main = window.Telegram?.WebApp?.MainButton;
    if (main) {
      if (state.selecting && state.picked.size) { main.setText(`Move ${state.picked.size} file(s)`); main.show(); }
      else main.hide();
    }
    $("select-toggle").classList.toggle("on", state.selecting);
    $("select-toggle").textContent = state.selecting ? "Done" : "Select";
    $("move-btn").disabled = state.picked.size === 0;
    $("trash-btn").disabled = state.picked.size === 0;
  }

  function endSelecting() {
    state.selecting = false;
    state.picked = new Set();
    updateBar();
  }

  function refreshCards() {
    document.querySelectorAll("#files .file").forEach((card) => {
      card.classList.toggle("picked", state.picked.has(Number(card.dataset.id)));
    });
    updateBar();
  }

  // ---- sheets (the panel that slides up over the drive) ----
  function stopMedia() {
    viewSeq++;
    viewStep = null;
    document.querySelectorAll("#sheet video, #sheet audio, #screen video").forEach((v) => {
      if (v.tagName === "AUDIO" && !v.paused && !v.ended) return showMini(v);
      killMedia(v);
    });
  }
  function killMedia(v) { v.pause(); v.removeAttribute("src"); v.load(); }
  function closeMini() {
    const bar = $("mini");
    bar.querySelectorAll("audio").forEach(killMedia);
    bar.replaceChildren();
    bar.hidden = true;
  }
  // Audio that is playing carries on in a bar above the tabs.
  function showMini(audio) {
    closeMini();
    $("mini").append(h("span", { text: audio.dataset.name || "Now playing" }),
      h("button", { text: "✕", "aria-label": "Stop playing", on: { click: closeMini } }), audio);
    $("mini").hidden = false;
  }

  let opener = null;
  function openSheet(title, children) {
    stopMedia();
    const box = $("sheet-box");
    box.innerHTML = "";
    box.appendChild(h("h3", { text: title }));
    children.forEach((c) => box.appendChild(c));
    box.appendChild(h("div", { className: "actions" },
      h("button", { text: "Close", on: { click: closeSheet } })));
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-modal", "true");
    box.setAttribute("aria-label", title);
    box.tabIndex = -1;
    if ($("sheet").hidden) opener = document.activeElement;
    $("sheet").hidden = false;
    box.focus({ preventScroll: true });
  }

  function closeSheet() {
    stopMedia();
    $("sheet").hidden = true;
    opener?.focus?.({ preventScroll: true });
  }

  // Full-page screens cover the drive and the tabs. The back button returns to the page underneath.
  let screenUp = null;    // where Back goes from the current screen; null closes it
  let screenList = null;  // redraws the list screen underneath a viewer
  let onList = false;     // true while that list is what is showing
  // up: the parent screen. self: redraw this list. viewer: Back returns to the last list. quiet: a redraw.
  function openScreen(title, children, { up = null, self = null, viewer = false, quiet = false } = {}) {
    if (!quiet) {
      if (!$("sheet").hidden) closeSheet();
      stopMedia();
    }
    if (viewer) screenUp = screenList;
    else { screenUp = up; screenList = self; }
    onList = !viewer && !!self;
    $("screen-title").textContent = title;
    document.title = `${title} · StormDrive`;
    $("screen-body").replaceChildren(...children);
    $("screen").hidden = false;
    document.body.classList.add("screen-open");
    $("screen-title").tabIndex = -1;
    if (!quiet) { $("screen-body").scrollTop = 0; $("screen-title").focus({ preventScroll: true }); }
    syncBack();
  }

  function goBack() {
    if (guest) return;
    if (!screenUp) return closeScreen();
    const up = screenUp;
    screenUp = null;
    stopMedia();
    up();
  }

  function closeScreen() {
    screenUp = screenList = null;
    onList = false;
    stopMedia();
    $("screen").hidden = true;
    $("screen-body").replaceChildren();
    document.body.classList.remove("screen-open");
    const tab = state.tab || "home";
    document.title = tab === "home" ? "StormDrive" : `${tabTitle(tab)} · StormDrive`;
    syncBack();
  }

  // ---- drive view ----
  // Pin and share only mean something inside a folder, so they are off everywhere else.
  function syncToolbar() {
    const inFolder = state.mode === "folder" && state.path !== "Root";
    ["pin-btn", "share-folder-btn"].forEach((id) => { $(id).disabled = !inFolder; });
  }
  function renderCrumb() {
    syncToolbar();
    const box = $("crumb");
    box.innerHTML = "";
    if (state.mode === "search") {
      box.appendChild(h("button", { text: state.query ? `Search: ${state.query}` : "Filtered files" }));
      return;
    }
    const parts = state.path.split("/");
    parts.forEach((part, i) => {
      const target = parts.slice(0, i + 1).join("/");
      box.appendChild(h("button", { text: part, on: { click: () => loadFolder(target) } }));
    });
    box.scrollLeft = box.scrollWidth;
  }

  function renderFolders(folders) {
    const fl = $("folders");
    fl.innerHTML = "";
    folders.forEach((f) => fl.appendChild(
      selectableFolder(f)));
    $("folders-wrap").hidden = folders.length === 0;
  }

  function renderFiles(list, reset) {
    const grid = $("files");
    if (reset) {
      releaseThumbs();
      grid.innerHTML = "";
    }
    list.forEach((f) => grid.appendChild(fileCard(f)));
    $("files-wrap").hidden = grid.children.length === 0;
    $("more").hidden = !state.hasMore;
  }

  // The length of a video, music or voice file, shown on its thumbnail and in its details.
  function fmtDuration(seconds) {
    const hours = Math.floor(seconds / 3600), mins = Math.floor((seconds % 3600) / 60);
    const two = (n) => String(n).padStart(2, "0");
    return hours ? `${hours}:${two(mins)}:${two(seconds % 60)}` : `${mins}:${two(seconds % 60)}`;
  }

  function durationBadge(seconds) {
    return seconds ? h("span", { className: "dur", text: fmtDuration(seconds) }) : null;
  }

  function fileCard(f, selectable = true) {
    const card = h("button", { className: "file" + (state.picked.has(f.id) ? " picked" : ""), "data-id": f.id });
    const thumb = h("div", { className: "thumb", "data-type": f.type }, icon(f.type, 24), durationBadge(f.duration));
    Object.assign(card.dataset, { size: f.size || "", at: Date.parse(f.stored_at) || "" });
    const tick = h("span", { className: "tick", text: "✓" });
    const sub = [fmtSize(f.size), f.tags && f.tags.length ? "#" + f.tags[0] : ""].filter(Boolean).join("  ");
    card.append(thumb, tick, h("div", { className: "meta", text: f.name }), h("div", { className: "meta sub", text: sub }));

    let from = null, moved = 0;
    const settle = () => { from = null; moved = 0; card.style.transform = ""; delete card.dataset.swipe; };
    // Swipe right to favourite. Swiping left does nothing: trashing is always an explicit action.
    card.addEventListener("pointermove", (e) => {
      if (!from) return;
      const dx = Math.max(0, e.clientX - from[0]);
      if (!moved && (dx < 14 || dx < 2 * Math.abs(e.clientY - from[1]))) return;
      clearTimeout(pressTimer);
      moved = dx;
      card.style.transform = `translateX(${Math.min(120, dx)}px)`;
      card.dataset.swipe = "fav";
    });
    card.addEventListener("pointerup", async () => {
      const dx = moved;
      settle();
      if (!dx) return;
      suppressClick = true;
      if (dx > 90) {
        try {
          await postJson("/api/favourite", { id: f.id, on: !f.favourite });
          setStatus(f.favourite ? "Removed from favourites." : "Added to favourites.");
          reload();
        } catch (e) { showError(e); }
      }
    });
    card.addEventListener("pointercancel", settle);

    card.addEventListener("pointerdown", (e) => {
      clearTimeout(pressTimer);
      suppressClick = false;
      if (!selectable) return;
      const list = document.documentElement.dataset.view === "list";
      from = e.pointerType === "touch" && list && !state.selecting ? [e.clientX, e.clientY] : null;
      pressTimer = setTimeout(() => {
        suppressClick = true;
        buzz();
        if (!state.selecting) { state.selecting = true; state.picked = new Set(); }
        togglePick(f.id);
        refreshCards();
      }, LONG_PRESS_MS);
    });
    ["pointerup", "pointerleave", "pointercancel"].forEach((ev) =>
      card.addEventListener(ev, () => clearTimeout(pressTimer)));

    card.addEventListener("click", () => {
      if (suppressClick) { suppressClick = false; return; }
      if (state.selecting) { togglePick(f.id); refreshCards(); return; }
      previewIds = [...card.parentNode.parentNode.querySelectorAll(".file[data-photo]")].map((c) => Number(c.dataset.id));
      audioIds = [...card.parentNode.parentNode.querySelectorAll(".file[data-audio]")].map((c) => Number(c.dataset.id));
      openFilePanel(f.id);
    });
    if (["audio", "music", "voice"].includes(f.type)) card.dataset.audio = "1";
    if (f.type === "photo" || f.type === "image") card.dataset.photo = "1";
    if (pref("thumbs") !== "off") loadThumb(f.id, thumb);
    return card;
  }

  function togglePick(id) {
    if (state.picked.has(id)) state.picked.delete(id); else state.picked.add(id);
    queueMicrotask(updateBar);
    buzz();
  }

  async function loadThumb(id, holder) {
    try {
      const res = await api(`/api/thumb/${id}?v=2`);
      const url = URL.createObjectURL(await res.blob());
      thumbUrls.push(url);
      const badge = holder.querySelector(".dur");  // keep the overlay when the picture arrives
      holder.replaceChildren(h("img", { src: url, alt: "" }), ...(badge ? [badge] : []));
    } catch (e) { /* keep the type label */ }
  }

  function listParams(offset) {
    return `sort=${state.sort}&type=${state.filter}&offset=${offset}`;
  }

  let listSeq = 0;      // newest list request wins
  let loadingMore = 0;

  async function loadFolder(path) {
    const seq = ++listSeq;
    if (state.path !== path || state.mode !== "folder") endSelecting();
    clearFolders();
    state.mode = "folder";
    state.path = path;
    state.query = "";
    state.offset = 0;
    $("q").value = "";
    setStatus("Loading...");
    try {
      const res = await api(`/api/folder?path=${encodeURIComponent(path)}&${listParams(0)}`);
      const data = await res.json();
      if (seq !== listSeq) return;
      renderCrumb();
      renderFolders(data.folders);
      $("files-title").textContent = `${data.total} file(s)`;
      state.hasMore = data.has_more;
      state.offset = data.files.length;
      renderFiles(data.files, true);
      setStatus(data.folders.length || data.files.length ? "" : "Nothing here yet.");
    } catch (e) { if (seq === listSeq) { setStatus(""); toast(e.message || "Could not load.", "Try again", reload); } }
  }

  // Extra search filters, sent with every search and "Load more".
  let adv = {};
  const hasAdv = () => Object.values(adv).some(Boolean);
  function searchUrl(q) {
    const extra = new URLSearchParams();
    if (adv.here && state.path !== "Root") extra.set("folder", state.path);
    ["fav", "shared", "dup", "days", "min", "max"].forEach((k) => { if (adv[k]) extra.set(k, adv[k]); });
    return `/api/search?sort=${state.sort}&q=${encodeURIComponent(q)}&${extra}`;
  }

  function clearSearch() {
    adv = {};
    $("filters-btn").classList.remove("on");
    loadFolder(state.path);
  }

  function searchNow() {
    clearTimeout(searchTimer);
    const q = $("q").value.trim();
    if (q || hasAdv()) runSearch(q); else loadFolder(state.path);
  }

  function openFilters() {
    const check = (key, label) => {
      const box = h("input", { type: "checkbox" });
      box.checked = !!adv[key];
      return { key, get: () => (box.checked ? "1" : ""), el: h("label", { className: "field" }, box, ` ${label}`) };
    };
    const choose = (key, label, options) => {
      const sel = h("select", { "aria-label": label }, ...options.map(([v, t]) => h("option", { value: v, text: t })));
      sel.value = adv[key] || "";
      return { key, get: () => sel.value, el: h("div", { className: "field" }, sel) };
    };
    const fields = [check("here", "Only this folder and its subfolders"), check("fav", "Favourites"),
      check("shared", "Shared"), check("dup", "Duplicates only"),
      choose("days", "Added", [["", "Added any time"], ["7", "Last 7 days"], ["30", "Last 30 days"], ["365", "Last year"]]),
      choose("min", "Minimum size", [["", "No minimum size"], ["1000000", "At least 1 MB"], ["10000000", "At least 10 MB"]]),
      choose("max", "Maximum size", [["", "No maximum size"], ["1000000", "Up to 1 MB"], ["10000000", "Up to 10 MB"]])];
    const apply = (values) => {
      adv = values;
      $("filters-btn").classList.toggle("on", hasAdv());
      closeSheet();
      searchNow();
    };
    openSheet("Search filters", [...fields.map((f) => f.el), h("div", { className: "actions" },
      h("button", { text: "Apply filters", on: { click: () => apply(Object.fromEntries(fields.map((f) => [f.key, f.get()]))) } }),
      h("button", { text: "Reset filters", on: { click: () => apply({}) } }))]);
  }

  async function runSearch(q) {
    const seq = ++listSeq;
    if (state.mode !== "search" || state.query !== q) endSelecting();
    state.mode = "search";
    state.query = q;
    state.offset = 0;
    setStatus("Searching...");
    try {
      const res = await api(`${searchUrl(q)}&${listParams(0)}`);
      const data = await res.json();
      if (seq !== listSeq) return;
      renderCrumb();
      renderFolders(data.folders || []);
      $("files-title").textContent = `${data.total} match(es)`;
      state.hasMore = data.has_more;
      state.offset = data.files.length;
      renderFiles(data.files, true);
      setStatus(data.files.length || data.folders?.length ? "" : "No matches.");
    } catch (e) { if (seq === listSeq) { setStatus(""); toast(e.message || "Could not load.", "Try again", reload); } }
  }

  async function loadMore() {
    const seq = listSeq;
    if (loadingMore === seq) return;
    loadingMore = seq;
    const base = state.mode === "search"
      ? searchUrl(state.query)
      : `/api/folder?path=${encodeURIComponent(state.path)}`;
    try {
      const res = await api(`${base}&${listParams(state.offset)}`);
      const data = await res.json();
      if (seq !== listSeq) return;
      state.hasMore = data.has_more;
      state.offset += data.files.length;
      renderFiles(data.files, false);
    } catch (e) { if (seq === listSeq) { setStatus(""); toast(e.message || "Could not load.", "Try again", reload); } }
    finally { if (loadingMore === seq) loadingMore = 0; }
  }

  const pickedFolders = new Set();
  function selectableFolder(f) {
    let timer = 0, held = false;
    const tile = folderTile(f.name, `${f.count} files${f.size ? " · " + fmtSize(f.size) : ""}`, () => {
      if (held) { held = false; return; }
      if (pickedFolders.size) toggleFolder(f.path, tile); else loadFolder(f.path);
    }, { color: f.color, icon: f.icon });
    tile.addEventListener("pointerdown", () => {
      held = false;
      timer = setTimeout(() => { held = true; buzz(); endSelecting(); toggleFolder(f.path, tile); }, LONG_PRESS_MS);
    });
    ["pointerup", "pointerleave", "pointercancel"].forEach((ev) => tile.addEventListener(ev, () => clearTimeout(timer)));
    tile.addEventListener("contextmenu", (e) => e.preventDefault());
    return tile;
  }
  function toggleFolder(path, tile) {
    if (pickedFolders.has(path)) pickedFolders.delete(path); else pickedFolders.add(path);
    tile.classList.toggle("picked", pickedFolders.has(path));
    $("folder-bar").hidden = !pickedFolders.size;
    $("folder-picked").textContent = `${pickedFolders.size} folder(s)`;
  }
  function clearFolders() {
    pickedFolders.clear();
    document.querySelectorAll(".folder.picked").forEach((t) => t.classList.remove("picked"));
    $("folder-bar").hidden = true;
  }
  async function actOnFolders(url, question) {
    const paths = [...pickedFolders];
    if (question && !(await confirmBox(`${question}\n${paths.map((p) => p.split("/").pop()).join(", ")}`.slice(0, 250)))) return;
    try {
      for (const path of paths) await postJson(url, { path });
      setStatus("Done.");
    } catch (e) { showError(e); }
    clearFolders();
    reload();
  }

  function reload() {
    if (onList && !$("screen").hidden) screenList();
    if (state.tab && state.tab !== "files") return showTab(state.tab);
    if (state.mode === "search") runSearch(state.query);
    else loadFolder(state.path);
  }

  async function openFile(id) {
    try {
      const res = await api(`/api/open/${id}`);
      const data = await res.json();
      if (tg && tg.openTelegramLink) tg.openTelegramLink(data.url);
      else window.open(data.url, "_blank", "noopener");
    } catch (e) { showError(e); }
  }

  function confirmBox(text) {
    if (tg && tg.showConfirm) {
      return new Promise((resolve) => tg.showConfirm(text, (ok) => resolve(ok)));
    }
    return Promise.resolve(window.confirm(text));
  }

  // ---- file panel ----
  async function openFilePanel(id) {
    try {
      const res = await api(`/api/file/${id}`);
      const f = await res.json();
      const nameInput = h("input", { value: f.name, maxlength: "200" });
      const tagInput = h("input", { value: f.tags.join(", "), placeholder: "tag, another tag" });
      const noteInput = h("textarea", { placeholder: "Note" }, f.note);
      noteInput.value = f.note;
      const favBtn = h("button", { text: f.favourite ? "★ Favourite" : "☆ Favourite" });

      const saveName = async () => {
        try {
          const data = await postJson("/api/rename", { id, name: nameInput.value });
          nameInput.value = data.name;
          setStatus("Renamed.");
          reload();
        } catch (e) { showError(e); }
      };
      const saveTags = async () => {
        try {
          await postJson("/api/tags", { id, tags: tagInput.value });
          setStatus("Tags saved.");
          reload();
        } catch (e) { showError(e); }
      };
      const saveNote = async () => {
        try {
          await postJson("/api/note", { id, note: noteInput.value });
          setStatus("Note saved.");
        } catch (e) { showError(e); }
      };
      favBtn.addEventListener("click", async () => {
        try {
          await postJson("/api/favourite", { id, on: !f.favourite });
          f.favourite = !f.favourite;
          paintFav(f.favourite);
          reload();
        } catch (e) { showError(e); }
      });

      const picture = h("div", { className: "thumb panel-thumb" }, icon(f.type, 24), durationBadge(f.duration));
      loadThumb(id, picture);
      const tile = (glyph, label, run) => h("button", { className: "tile", on: { click: run } }, icon(glyph, 22), h("span", { text: label }));
      const paintFav = (on) => favBtn.replaceChildren(icon("star", 22), h("span", { text: on ? "Unfavourite" : "Favourite" }));
      favBtn.className = "tile";
      paintFav(f.favourite);
      const row = (label, value, ...body) => h("details", {},
        h("summary", {}, h("span", { text: label }), h("small", { text: value })), ...body);
      const kind = h("select", { "aria-label": "Type" }, ...[...new Set(["photo", "video", "document", "audio", "other", f.type])].map((v) => h("option", { value: v, text: v })));
      kind.value = f.type;
      kind.addEventListener("change", async () => {
        try { await postJson("/api/type", { id, type: kind.value }); reload(); openFilePanel(id); } catch (e) { showError(e); }
      });
      const ext = f.name.includes(".") ? f.name.split(".").pop().toUpperCase() : f.type;
      const facts = [["Folder", f.folder.split("/").join(" › ")], ["Size", fmtSize(f.size) || "Unknown"],
        ["Added", String(f.stored_at || "").slice(0, 10)],
        ...(f.duration ? [["Length", fmtDuration(f.duration)]] : [])];
      const playable = ["video", "audio", "music", "voice"].includes(f.type);
      openSheet("File", [
        h("div", { className: "filehead" }, picture,
          h("div", {}, h("b", { text: f.name }), h("small", { text: `${ext} · ${fmtSize(f.size) || "size unknown"}` }),
            h("div", { className: "tag-row" }, ...f.tags.map((t) => h("span", { className: "tag", text: t })))) ),
        h("div", { className: "tiles" },
          f.type === "photo" || f.type === "image" ? tile("photo", "Preview", () => showPreview(id)) : null,
          playable ? tile("play", "Play", () => playVideo(id, f.type === "video" ? "video" : "audio")) : null,
          tile("share", "Share", () => openShareSheet({ id })),
          /\.pdf$/i.test(f.name) ? tile("document", "View", () => showPdf(id, f.name)) : null,
          tile("download", "Download", () => download(id)),
          favBtn),
        h("div", { className: "menu" },
          row("Rename", "", h("div", { className: "field" }, nameInput, h("button", { text: "Save name", on: { click: saveName } }))),
          row("Tags", f.tags.join(", ") || "None", h("div", { className: "field" }, tagInput, h("button", { text: "Save tags", on: { click: saveTags } }))),
          row("Note", f.note ? "Added" : "None", h("div", { className: "field" }, noteInput, h("button", { text: "Save note", on: { click: saveNote } }))),
          h("button", { text: "Move", on: { click: () => { closeSheet(); state.picked = new Set([id]); openPicker(); } } }),
          h("button", { text: "Copy", on: { click: () => { state.picked = new Set([id]); closeSheet(); $("copy-btn").click(); } } }),
          row("Type", f.type, h("div", { className: "field" }, kind)),
          h("button", { text: "Open in chat", on: { click: () => openFile(id) } })),
        h("dl", { className: "facts" }, ...facts.flatMap(([k, v]) => [h("dt", { text: k }), h("dd", { text: v })])),
        h("div", { className: "menu" }, h("button", { className: "danger", text: "Move to Trash", on: { click: () => trashOne(id) } })),
      ]);
    } catch (e) { showError(e); }
  }

  let previewUrl = null;
  let viewSeq = 0;
  let audioIds = [];
  let shuffle = false;
  let viewStep = null;
  let previewIds = [];
  async function showPreview(id) {
    const seq = ++viewSeq;
    try {
      const res = await api(`/api/preview/${id}`);
      const blob = await res.blob();
      if (seq !== viewSeq) return; // closed, or a newer picture was asked for
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = URL.createObjectURL(blob);
      const img = h("img", { className: "preview", src: previewUrl, alt: "", draggable: "false" });
      const at = previewIds.indexOf(id);
      const prev = at < 0 ? undefined : previewIds[at - 1];
      const next = at < 0 ? undefined : previewIds[at + 1];
      let start = null;
      let swiped = false;
      let pan = [0, 0];
      img.addEventListener("pointerdown", (e) => {
        start = [e.clientX, e.clientY]; swiped = false;
        if (img.classList.contains("zoom")) img.setPointerCapture(e.pointerId);
      });
      img.addEventListener("pointermove", (e) => {
        if (!start || !e.buttons || !img.classList.contains("zoom")) return;
        const dx = e.clientX - start[0], dy = e.clientY - start[1];
        if (Math.abs(dx) + Math.abs(dy) > 4) swiped = true;  // a drag is not a tap
        const limit = (d, size) => Math.max(-size * 0.75, Math.min(size * 0.75, d));
        img.classList.add("dragging");
        img.style.transform = `translate(${limit(pan[0] + dx, img.offsetWidth)}px, ${limit(pan[1] + dy, img.offsetHeight)}px) scale(2.5)`;
      });
      img.addEventListener("pointerup", (e) => {
        img.classList.remove("dragging");
        if (start && img.classList.contains("zoom") && swiped) {
          const at = new DOMMatrix(getComputedStyle(img).transform);
          pan = [at.m41, at.m42];
        }
        if (!start || img.classList.contains("zoom")) return;
        const dx = e.clientX - start[0];
        if (Math.abs(dx) < 60 || Math.abs(dx) < 2 * Math.abs(e.clientY - start[1])) return;
        swiped = true;
        const to = dx < 0 ? next : prev;
        if (to !== undefined) showPreview(to);
      });
      img.addEventListener("click", () => {
        if (swiped) return;
        pan = [0, 0];
        img.style.transform = "";
        img.classList.toggle("zoom");
      });
      const at2 = previewIds.indexOf(id);
      const bar = (glyph, label, to, run) => {
        const node = h("button", { className: "viewer-btn", "aria-label": label, on: { click: run || (() => showPreview(to)) } },
          icon(glyph, 22), h("small", { text: label }));
        if (!run && to === undefined) node.disabled = true;
        return node;
      };
      openScreen("Preview", [
        h("div", { className: "counter", text: at2 < 0 || previewIds.length < 2 ? "" : `${at2 + 1} / ${previewIds.length}` }),
        h("div", { className: "stage screen-stage" }, img),
        h("div", { className: "viewer-bar" },
          bar("back", "Previous", prev),
          bar("download", "Download", undefined, () => download(id)),
          bar("share", "Share", undefined, () => openShareSheet({ id })),
          bar("info", "File info", undefined, () => openFilePanel(id)),
          bar("forward", "Next", next))], { viewer: true });
      viewStep = (dir) => { const to = dir < 0 ? prev : next; if (to !== undefined) showPreview(to); };
    } catch (e) { if (seq === viewSeq) showError(e); }
  }

  async function playableUrl(id) {
    const { url } = await postJson("/api/stream-token", { id });
    // Check the link first, so a too-large file shows its message instead of a blank player.
    const check = await fetch(url, { headers: { Range: "bytes=0-0" } });
    if (!check.ok) throw new Error((await check.json().catch(() => ({}))).error || "This file cannot be played here.");
    return url;
  }

  async function playVideo(id, tag = "video") {
    const seq = ++viewSeq;
    try {
      const url = await playableUrl(id);
      if (seq !== viewSeq) return;
      const media = h(tag, { className: "preview", controls: "", playsinline: "", preload: "metadata", src: url });
      closeMini();
      document.querySelectorAll("#sheet audio").forEach(killMedia);
      media.addEventListener("loadedmetadata", () => {
        const saved = Number(pref(`at:${id}`)) || 0;
        if (saved > 5 && saved < media.duration - 5) media.currentTime = saved;
      }, { once: true });
      media.addEventListener("timeupdate", () => { if (media.currentTime) pref(`at:${id}`, String(Math.floor(media.currentTime))); });
      media.dataset.name = document.querySelector(`.file[data-id="${id}"] .meta`)?.textContent || "";
      const speed = h("select", { "aria-label": "Playback speed" },
        ...[0.5, 1, 1.25, 1.5, 2].map((v) => h("option", { value: String(v), text: `${v}x` })));
      speed.value = "1";
      speed.addEventListener("change", () => { media.defaultPlaybackRate = media.playbackRate = Number(speed.value); });
      const loop = h("button", { text: "Repeat off", on: { click: () => {
        media.loop = !media.loop;
        loop.textContent = media.loop ? "Repeat on" : "Repeat off";
      } } });
      const note = h("div", { className: "info" });
      let retried = false;
      media.addEventListener("error", async () => {
        if (!media.getAttribute("src")) return; // the player was closed
        if (retried) { note.textContent = "Cannot play this here. The format may not be supported; try Download."; return; }
        retried = true; // the link may have expired: get a new one and resume
        const at = media.currentTime;
        try {
          media.src = await playableUrl(id);
          media.addEventListener("loadedmetadata", () => { media.currentTime = at; }, { once: true });
        } catch (e) { note.textContent = e.message; }
      });
      const at = tag === "audio" ? audioIds.indexOf(id) : -1;
      const go = (step) => {
        const others = audioIds.filter((x) => x !== id);
        const to = shuffle && step > 0 ? others[Math.floor(Math.random() * others.length)] : audioIds[at + step];
        if (to !== undefined) playVideo(to, "audio").then(() => document.querySelector("#sheet audio")?.play().catch(() => {}));
      };
      let playlist = null;
      if (at >= 0 && audioIds.length > 1) {
        const mix = h("button", { text: shuffle ? "Shuffle on" : "Shuffle off", on: { click: () => {
          shuffle = !shuffle;
          mix.textContent = shuffle ? "Shuffle on" : "Shuffle off";
        } } });
        playlist = h("div", { className: "actions" }, h("button", { text: "Previous", on: { click: () => go(-1) } }),
          h("button", { text: "Next", on: { click: () => go(1) } }), mix);
        media.addEventListener("ended", () => { if (media.closest("#mini") || pref("autonext") === "off") closeMini(); else go(1); });
      }
      const controls = h("div", { className: "actions" }, speed, loop,
        h("button", { className: "primary", text: "Download", on: { click: () => download(id) } }),
        h("button", { text: "File info", on: { click: () => openFilePanel(id) } }));
      if (tag === "video") {
        media.classList.add("player");
        media.removeAttribute("controls");
        openScreen("Video", [videoDeck(media), note, controls], { viewer: true });
      } else {
        openSheet("Player", [media, note, ...(playlist ? [playlist] : []), controls]);
      }
    } catch (e) { if (seq === viewSeq) showError(e); }
  }

  // Custom controls for the video page: big centre play button, seek bar, skip, mute and full screen.
  function videoDeck(media) {
    const clock = (t) => { t = Math.floor(Number(t) || 0); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
    const seek = h("input", { type: "range", min: "0", max: "1000", value: "0", className: "seek", "aria-label": "Seek" });
    const time = h("span", { className: "time", text: "0:00 / 0:00" });
    const toggle = () => (media.paused ? media.play().catch(() => {}) : media.pause());
    const big = h("button", { className: "vbig", "aria-label": "Play", on: { click: toggle } }, icon("play", 30));
    const playBtn = h("button", { className: "vbtn primary-round", "aria-label": "Play", on: { click: toggle } }, icon("play", 24));
    const skip = (d) => () => { media.currentTime = Math.max(0, Math.min(media.duration || 0, media.currentTime + d)); };
    const mute = h("button", { className: "vbtn", "aria-label": "Mute", on: { click: () => { media.muted = !media.muted; paint(); } } }, icon("sound", 22));
    const full = h("button", { className: "vbtn", "aria-label": "Full screen", on: { click: () => {
      const enter = media.requestFullscreen || media.webkitRequestFullscreen;
      if (enter) enter.call(media);
    } } }, icon("expand", 22));
    const deck = h("div", { className: "vdeck paused" }, media, big,
      h("div", { className: "vbar" }, time, seek,
        h("div", { className: "vrow" }, h("button", { className: "vbtn skip", "aria-label": "Back 10 seconds", on: { click: skip(-10) } }, "-10"),
          playBtn,
          h("button", { className: "vbtn skip", "aria-label": "Forward 10 seconds", on: { click: skip(10) } }, "+10"),
          mute, full)));
    const paint = () => {
      const total = media.duration || 0;
      deck.classList.toggle("paused", media.paused);
      playBtn.replaceChildren(icon(media.paused ? "play" : "pause", 24));
      mute.replaceChildren(icon(media.muted ? "mute" : "sound", 22));
      mute.classList.toggle("on", media.muted);
      time.textContent = `${clock(media.currentTime)} / ${clock(total)}`;
      if (!seek.matches(":active")) seek.value = String(total ? Math.round((1000 * media.currentTime) / total) : 0);
    };
    seek.addEventListener("input", () => { if (media.duration) media.currentTime = (Number(seek.value) / 1000) * media.duration; });
    ["play", "pause", "timeupdate", "loadedmetadata", "ended", "volumechange"].forEach((ev) => media.addEventListener(ev, paint));
    paint();
    return deck;
  }

  const asks = () => pref("confirm") !== "off";

  async function trashOne(id) {
    if (asks() && !(await confirmBox("Move this file to Trash? It stays there for 30 days."))) return;
    try {
      await postJson("/api/trash", { ids: [id] });
      closeSheet();
      offerUndo("Moved to Trash.", [id]);
      reload();
    } catch (e) { showError(e); }
  }

  // ---- selection actions ----
  async function trashPicked() {
    const ids = Array.from(state.picked);
    if (!ids.length) return;
    if (asks() && !(await confirmBox(`Move ${ids.length} file(s) to Trash? They stay there for 30 days.`))) return;
    try {
      const data = await inBatches("/api/trash", ids);
      endSelecting();
      offerUndo(`Moved ${data.trashed} file(s) to Trash.`, ids);
      reload();
    } catch (e) { showError(e); }
  }

  async function openPicker() {
    if (!state.picked.size) return;
    try {
      const res = await api("/api/folders");
      const data = await res.json();
      const list = $("picker-list");
      list.innerHTML = "";
      data.folders.forEach((path) => {
        list.appendChild(h("button", { text: path.split("/").join(" › "), on: { click: () => moveTo(path) } }));
      });
      $("picker").hidden = false;
    } catch (e) { showError(e); }
  }

  async function moveTo(dest) {
    const ids = Array.from(state.picked);
    try {
      const data = await inBatches("/api/move", ids, { dest });
      $("picker").hidden = true;
      endSelecting();
      setStatus(`Moved ${data.moved} file(s).`);
      reload();
    } catch (e) { $("picker").hidden = true; showError(e); }
  }

  // ---- folder actions ----
  async function openFolderMove(path, mode = "move") {
    const copy = mode === "copy";
    const verb = copy ? "Copy" : "Move";
    try {
      const { folders } = await (await api("/api/folders")).json();
      const label = (p) => p.split("/").join(" › ");
      const targets = folders.filter((d) => d !== path && !d.startsWith(path + "/")
        && d !== parentOf(path));
      openSheet(`${verb} ${path.split("/").pop()} to`, targets.length ? targets.map((dest) =>
        h("button", { text: label(dest), on: { click: async () => {
          if (!(await confirmBox(`${verb} ${label(path)} and everything in it to ${label(dest)}?`.slice(0, 250)))) return;
          if (copy) openSheet("Copying. Keep this open.", []);
          try {
            const data = await postJson(`/api/folder/${mode}`, { path, dest });
            closeSheet();
            loadFolder(data.path);
          } catch (e) { closeSheet(); showError(e); }
        } } })) : [h("div", { text: `No other folder to ${mode} it to.` })]);
    } catch (e) { showError(e); }
  }

  function openFolderPanel() {
    if (state.mode !== "folder") { setStatus("Open a folder first."); return; }
    const path = state.path;
    const newInput = h("input", { placeholder: "New folder name", maxlength: "200" });
    let color = "blue", iconName = "folder";
    const colorDots = h("div", { className: "picks colors" });
    const iconRow = h("div", { className: "picks icons" });
    const paintPicks = () => {
      colorDots.replaceChildren(...FOLDER_COLORS.map((c) => h("button", {
        className: "dot tone-" + c, "aria-label": c + " colour", "aria-pressed": String(c === color),
        on: { click: () => { color = c; paintPicks(); } } })));
      iconRow.replaceChildren(...FOLDER_ICONS.map((n) => h("button", {
        className: "pick", "aria-label": n, "aria-pressed": String(n === iconName),
        on: { click: () => { iconName = n; paintPicks(); } } }, icon(n, 22))));
    };
    paintPicks();
    const children = [
      h("div", { className: "sheet-head" }, icon("folder", 28), h("b", { text: "New folder" }),
        h("small", { text: "Choose a name, a colour and an icon" })),
      colorDots, iconRow,
      h("div", { className: "info" }, `Current folder: ${path.split("/").join(" › ")}`),
      h("div", { className: "field" }, newInput,
        h("button", { className: "primary", text: "Create", on: { click: async () => {
          try {
            const data = await postJson("/api/folder/create", { parent: path, name: newInput.value, color, icon: iconName });
            closeSheet();
            setStatus(`Created ${data.path.split("/").pop()}.`);
            loadFolder(data.path);
          } catch (e) { showError(e); }
        } } })),
    ];
    if (path !== "Root") {
      const renameInput = h("input", { value: path.split("/").pop(), maxlength: "200" });
      children.push(
        h("button", { text: "Move folder", on: { click: () => openFolderMove(path) } }),
        h("button", { text: "Copy folder", on: { click: () => openFolderMove(path, "copy") } }),
        h("div", { className: "field" }, renameInput,
          h("button", { text: "Rename", on: { click: async () => {
            try {
              const data = await postJson("/api/folder/rename", { path, name: renameInput.value });
              closeSheet();
              loadFolder(data.path);
            } catch (e) { showError(e); }
          } } })),
        h("div", { className: "actions" },
          h("button", { className: "danger", text: "Move folder to Trash", on: { click: async () => {
            if (!(await confirmBox("Move this folder and everything in it to Trash?"))) return;
            try {
              const data = await postJson("/api/folder/trash", { path });
              closeSheet();
              setStatus(`Moved ${data.trashed} file(s) to Trash.`);
              loadFolder(parentOf(path));
            } catch (e) { showError(e); }
          } } })));
    }
    openSheet("Folder", children);
  }

  async function togglePin() {
    try {
      const { pinned } = await postJson("/api/pin", { path: state.path });
      setStatus(pinned ? "Folder pinned." : "Folder unpinned.");
    } catch (e) { showError(e); }
  }

  function parentOf(path) {
    return path.split("/").slice(0, -1).join("/") || "Root";
  }

  // ---- Trash ----
  function daysLeft(deleted) {
    const at = Date.parse(deleted);
    return Number.isNaN(at) ? "" : ` · ${Math.max(0, Math.ceil(30 - (Date.now() - at) / 864e5))} days left`;
  }

  async function deleteForever(files) {
    const what = files.length === 1 ? `“${files[0].name}”` : `${files.length} files`;
    if (!(await confirmBox(`Delete ${what.slice(0, 150)} for good? This cannot be undone.`))) return;
    let left = 0;
    try {
      for (let i = 0; i < files.length; i += 50) {
        const data = await postJson("/api/trash/delete", { ids: files.slice(i, i + 50).map((f) => f.id) });
        left += data.left_in_archive;
      }
      setStatus(left ? `Deleted from the drive, but ${left} file(s) are still in the Telegram archive.` : "Deleted for good.");
    } catch (e) { showError(e); }
    openTrash();
    reload();
  }

  async function openTrash() {
    try {
      const res = await api("/api/trash");
      const data = await res.json();
      const rows = data.files.length
        ? data.files.map((f) => h("div", { className: "listrow" },
            h("div", { className: "label" }, h("div", { className: "one", text: f.name }),
              h("small", { className: "one hint", text: `${fmtSize(f.size) || "size unknown"}${daysLeft(f.deleted_at)}` }),
              h("small", { className: "one hint", text: f.folder.split("/").join(" › ") })),
            h("button", { text: "Restore", on: { click: async () => {
              try {
                await postJson("/api/restore", { ids: [f.id] });
                openTrash();
                reload();
              } catch (e) { showError(e); }
            } } }),
            h("button", { className: "danger", text: "Delete", on: { click: () => deleteForever([f]) } })))
        : [emptyState("Trash is empty", "Files you delete stay here for 30 days, then they are removed for good.")];
      if (data.files.length > 1) rows.unshift(h("button", { text: "Restore all shown", on: { click: async () => {
        try {
          for (let i = 0; i < data.files.length; i += 50) await postJson("/api/restore", { ids: data.files.slice(i, i + 50).map((f) => f.id) });
        } catch (e) { showError(e); }
        openTrash();
        reload();
      } } }));
      if (data.files.length) rows.push(h("button", { className: "danger", text: "Empty Trash", on: { click: () => deleteForever(data.files) } }));
      rows.forEach((row) => { if (row.classList?.contains("listrow")) row.querySelectorAll("button").forEach((b) => {
        const label = b.textContent;
        b.setAttribute("aria-label", label);
        b.classList.add("icon-action");
        b.replaceChildren(icon(label === "Restore" ? "restore" : "trash", 20));
      }); });
      openScreen("Trash", [h("p", { className: "info", text: "Deleted files are kept here for 30 days." }), ...rows]);
    } catch (e) { showError(e); }
  }

  // ---- timeline and storage ----
  async function openTimeline(quiet) {
    try {
      const data = await (await api("/api/timeline")).json();
      const rows = data.quick.concat(data.months).map((p) =>
        menuRow("recent", `${p.label} (${p.count})`, () => showPeriod(p.key)));
      openScreen("Timeline", [h("div", { className: "menu" }, ...rows)], { self: () => openTimeline(true), quiet: quiet === true });
    } catch (e) { showError(e); }
  }

  async function showPeriod(key, shown = 60, quiet = false) {
    try {
      const url = `/api/timeline/files?key=${encodeURIComponent(key)}&sort=${state.sort}`;
      let data, files = [];
      do {
        data = await (await api(`${url}&offset=${files.length}`)).json();
        files = files.concat(data.files);
      } while (data.has_more && files.length < shown && data.files.length);
      const body = files.length
        ? [h("div", { className: "info", text: `${data.total} file(s)` }), h("div", { className: "grid" }, ...files.map((f) => fileCard(f, false)))]
        : [emptyState("Nothing stored in this period", "Pick another period.")];
      if (data.has_more) body.push(button("Load more", () => showPeriod(key, files.length + 60, true)));
      openScreen(data.title, body, { up: () => openTimeline(), self: () => showPeriod(key, shown, true), quiet });
    } catch (e) { showError(e); }
  }

  // A line of total stored bytes per day, from the daily size history.
  function trend(rows) {
    if (rows.length < 2) return h("div", { className: "info", text: "The history fills in one point a day." });
    const max = Math.max(...rows.map((r) => r.bytes)) || 1;
    const pts = rows.map((r, i) => `${(10 + (i * 300) / (rows.length - 1)).toFixed(1)},${(130 - (r.bytes * 110) / max).toFixed(1)}`).join(" ");
    const node = svg("svg", { viewBox: "0 0 320 140", class: "trend", role: "img", "aria-label": "Stored size over time" });
    node.append(svg("polyline", { points: pts, fill: "none", stroke: "currentColor", "stroke-width": 2.5, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    const [lx, ly] = pts.split(" ").pop().split(",");
    node.append(svg("circle", { cx: lx, cy: ly, r: 4, fill: "currentColor" }));
    return h("div", { className: "chart" }, node, h("small", { text: `${rows[0].day} to ${rows[rows.length - 1].day}` }));
  }
  async function openStorage(path = "Root", quiet = false) {
    try {
      const data = await (await api(`/api/storage?path=${encodeURIComponent(path)}`)).json();
      const total = data.size || 1;
      const types = data.types.map((t) => h("div", { className: "listrow" },
        h("div", { className: "label", text: t.type }),
        h("div", { className: "info", text: `${fmtSize(t.size)} (${Math.round((t.size * 100) / total)}%)` })));
      const folders = data.folders.map((f) => menuRow("folder",
        `${f.name} · ${f.count} file(s) · ${fmtSize(f.size) || "0 B"}`, () => openStorage(f.path)));
      const history = async (days) => (await (await api(`/api/size-history?days=${days}`)).json()).days;
      const chart = h("div", { className: "chart-wrap" }, trend(await history(30)));
      const periods = [["1M", 30], ["3M", 90], ["6M", 180], ["1Y", 365]];
      const pick = h("div", { className: "segment wide" }, ...periods.map(([label, days], i) => h("button", {
        text: label, className: i === 0 ? "on" : "", "aria-pressed": String(i === 0),
        on: { click: async () => {
          [...pick.children].forEach((b, j) => { b.classList.toggle("on", j === i); b.setAttribute("aria-pressed", String(j === i)); });
          try { chart.replaceChildren(trend(await history(days))); } catch (e) { showError(e); }
        } } })));
      openScreen(`Storage: ${data.path.split("/").join(" › ")}`, [
        hero({ size: data.size, types: data.types }),
        h("div", { className: "info", text: `${data.count} file(s) in this folder and its subfolders` }),
        button("Show in Files", () => { closeScreen(); openFolder(data.path); }),
        h("h3", { text: "By folder" }),
        folders.length ? h("div", { className: "menu" }, ...folders) : h("div", { className: "info", text: "No subfolders here." }),
        h("h3", { text: "By type" }), ...types,
        h("h3", { text: "Whole drive over time" }), pick, chart,
      ], { up: path === "Root" ? null : () => openStorage(parentOf(path)), self: () => openStorage(path, true), quiet });
    } catch (e) { showError(e); }
  }

  // ---- backup ----
  async function openBackup() {
    try {
      const data = await (await api("/api/activity")).json();
      const last = data.backups.find((b) => b.age);
      const status = h("div", { className: "info", role: "status" });
      const runBtn = h("button", { className: "primary", text: "Run backup" });
      runBtn.addEventListener("click", async () => {
        runBtn.disabled = true;
        status.textContent = "Taking a backup...";
        try {
          await postJson("/api/backup", {});
          status.textContent = "Backup sent to your chat.";
          openBackup();
        } catch (e) {
          status.textContent = "";
          showError(e);
        } finally { runBtn.disabled = false; }
      });
      openScreen("Backup", [
        h("div", { className: "backup-card" }, icon("cloud", 40),
          h("b", { text: last ? "Last backup" : "No backup yet" }),
          h("small", { text: last ? `${last.status} · ${last.age}` : "Run a backup to keep a copy in your chat." })),
        h("div", { className: "actions" }, runBtn, button("View history", () => openActivity("backups"))),
        status,
      ]);
    } catch (e) { showError(e); }
  }

  // ---- share links ----
  async function openShares() {
    try {
      const data = await (await api("/api/shares")).json();
      const row = (title, item, payload) => {
        const link = h("div", { className: "info" });
        const btn = (text, fn) => h("button", { text, on: { click: fn } });
        const copy = () => Promise.resolve().then(() => navigator.clipboard.writeText(item.url))
          .then(() => { link.textContent = "Link copied."; }, () => { link.textContent = item.url; });
        const expires = item.expires_at ? "expires " + String(item.expires_at).slice(0, 16).replace("T", " ") : "no expiry";
        return h("div", { className: "share-row" },
          h("div", { className: "label", text: title }),
          h("div", { className: "info", text: `${item.once ? "One-time link, " : ""}${expires}` }),
          h("div", { className: "actions" }, btn("Copy link", copy),
            btn("Send", () => window.Telegram.WebApp.openTelegramLink("https://t.me/share/url?url=" + encodeURIComponent(item.url))),
            btn("Revoke", async () => {
              if (await confirmBox(`Revoke the link for ${title}? It will stop working.`.slice(0, 250))) revokeShare(payload);
            })),
          link);
      };
      const rows = [
        ...data.files.map((f) => row(f.name, f, { kind: "file", id: f.id })),
        ...data.folders.map((f) => row("Folder " + f.path.split("/").join(" › "), f, { kind: "folder", path: f.path })),
      ];
      if (!rows.length) rows.push(h("div", { className: "info", text: "No active links." }));
      rows.push(h("div", { className: "actions" },
        h("button", { text: "Revoked and used", on: { click: () => openActivity("ended") } }),
        h("button", { text: "Expired", on: { click: () => openActivity("expired") } })));
      openScreen("Share links", rows);
    } catch (e) { showError(e); }
  }

  async function revokeShare(payload) {
    try {
      await postJson("/api/shares/revoke", payload);
      openShares();
    } catch (e) { showError(e); }
  }

  // ---- upload and share ----
  // One queue for every upload. It lives as long as the Mini App stays open.
  let queue = [];
  let pumping = false;
  const queueBox = h("div", {});
  const queueChip = h("button", { id: "queue-chip", hidden: "", on: { click: () => openUploads() } });
  queueChip.hidden = true;
  document.body.appendChild(queueChip);

  const waiting = () => queue.filter((u) => u.state === "waiting" || u.state === "active");
  const retryable = (u) => (u.state === "failed" || u.state === "cancelled") && !u.tooBig;
  const pausable = (u) => u.state === "waiting" || (u.state === "active" && !u.finishing);
  const cancellable = (u) => (u.state === "waiting" || u.state === "paused" || u.state === "active") && !u.finishing;
  const CHUNK_BYTES = 2 * 1024 * 1024; // each chunk is sent on its own, so a pause or dropped connection loses at most one chunk
  const authHeaders = (extra = {}) => ({ "X-Init-Data": initData, ...extra });
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function setItem(item, state, note) {
    item.state = state;
    item.note = note;
    renderQueue();
  }

  function progressTo(item, offset) {
    item.progress = item.file.size ? Math.round((100 * offset) / item.file.size) : 100;
    if (item.state === "active") setItem(item, "active", `Uploading ${item.progress}%`);
  }

  // A fetch that retries a few times on network errors. Aborts (pause or cancel) are never retried.
  async function send(item, url, init = {}) {
    for (let attempt = 0; ; attempt += 1) {
      try {
        return await fetch(url, { ...init, signal: item.ctrl.signal });
      } catch (e) {
        if (e.name === "AbortError" || attempt >= 3) throw e;
        await sleep(1000 * 2 ** attempt);
      }
    }
  }

  const readJson = async (res) => { try { return await res.json(); } catch (e) { return {}; } };

  // Removes the server's copy of an unfinished upload.
  function forgetRemote(item) {
    if (item.uploadId) {
      fetch(`/api/upload/${item.uploadId}`, { method: "DELETE", headers: authHeaders() }).catch(() => {});
      item.uploadId = null;
    }
  }

  function cancelUpload(item) {
    if (!cancellable(item)) return;
    if (item.state === "active") {
      item.state = "cancelled"; // set first, so the aborted request is not reported as a pause
      item.note = "Cancelled";
      forgetRemote(item);
      item.ctrl?.abort();
      renderQueue();
    } else {
      forgetRemote(item);
      setItem(item, "cancelled", "Cancelled");
    }
  }

  // Pausing keeps the server's copy, so resuming continues from the same byte.
  function pauseUpload(item) {
    if (!pausable(item)) return;
    item.paused = true;
    setItem(item, "paused", "Paused");
    item.ctrl?.abort();
  }

  function resumeUpload(item) {
    if (item.state !== "paused") return;
    item.paused = false;
    setItem(item, "waiting", "Waiting");
    pump();
  }

  function requeue(item, force) {
    item.force = force;
    item.paused = false;
    setItem(item, "waiting", "Waiting");
    pump();
  }

  function renderQueue() {
    const rows = queue.map((u) => {
      const btn = (text, fn) => h("button", { text, on: { click: fn } });
      const controls = [];
      if (pausable(u)) controls.push(btn("Pause", () => pauseUpload(u)));
      if (u.state === "paused") controls.push(btn("Resume", () => resumeUpload(u)));
      if (cancellable(u)) controls.push(btn("Cancel", () => cancelUpload(u)));
      if (u.state === "duplicate") controls.push(btn("Keep both", () => requeue(u, true)));
      if (retryable(u)) controls.push(btn("Retry", () => requeue(u, u.force)));
      return h("div", { className: "field upload-row" },
        h("div", { className: "label" }, h("span", { text: `${u.file.name} · ${u.folder} · ${u.note}` }),
          ["active", "paused", "done"].includes(u.state)
            ? h("progress", { max: "100", value: String(u.state === "done" ? 100 : u.progress || 0) }) : null),
        ...controls);
    });
    const all = [];
    const add = (show, text, fn) => { if (show) all.push(h("button", { text, on: { click: fn } })); };
    add(queue.some(pausable), "Pause all", () => queue.filter(pausable).forEach(pauseUpload));
    add(queue.some((u) => u.state === "paused"), "Resume all", () => queue.filter((u) => u.state === "paused").forEach(resumeUpload));
    add(queue.some(cancellable), "Cancel all", () => queue.filter(cancellable).forEach(cancelUpload));
    add(queue.some(retryable), "Retry failed", () => queue.filter(retryable).forEach((u) => requeue(u, u.force)));
    add(queue.some((u) => u.state === "done"), "Clear completed", () => {
      queue = queue.filter((u) => u.state !== "done");
      renderQueue();
    });
    queueBox.replaceChildren(h("div", { className: "actions" }, ...all), ...rows);
    const done = queue.filter((u) => u.state === "done").length;
    queueChip.hidden = !queue.length;
    queueChip.textContent = `Uploads ${done}/${queue.length}`;
  }

  // Sends one file: start a session, send its bytes in chunks, then store it.
  // Every step is idempotent, so a paused or failed file resumes from the position the server already has.
  async function sendFile(item) {
    item.ctrl = new AbortController();
    try {
      if (!item.uploadId) {
        setItem(item, "active", "Starting");
        const res = await send(item, "/api/upload/start", {
          method: "POST", headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ name: item.file.name, size: item.file.size, folder: item.folder }) });
        const data = await readJson(res);
        if (!res.ok) return setItem(item, "failed", data.error || "Could not start the upload.");
        item.uploadId = data.id;
      }
      const id = item.uploadId;
      const status = await send(item, `/api/upload/${id}`, { headers: authHeaders() });
      if (status.status === 404) {
        item.uploadId = null;
        return setItem(item, "failed", "The upload expired. Retry to start it again.");
      }
      let offset = (await readJson(status)).received || 0;
      progressTo(item, offset);
      while (offset < item.file.size) {
        const res = await send(item, `/api/upload/${id}/chunk?offset=${offset}`, {
          method: "POST", headers: authHeaders({ "Content-Type": "application/octet-stream" }),
          body: item.file.slice(offset, offset + CHUNK_BYTES) });
        const data = await readJson(res);
        if (res.ok || res.status === 409) {
          offset = data.received;
          progressTo(item, offset);
        } else if (res.status === 404) {
          item.uploadId = null;
          return setItem(item, "failed", "The upload expired. Retry to start it again.");
        } else {
          return setItem(item, "failed", data.error || "Upload failed. Retry to resume.");
        }
      }
      item.finishing = true;
      setItem(item, "active", "Saving to Telegram...");
      const done = await send(item, `/api/upload/${id}/finish${item.force ? "?force=1" : ""}`, {
        method: "POST", headers: authHeaders({ "Content-Type": "application/json" }), body: "{}" });
      item.finishing = false;
      const data = await readJson(done);
      if (done.ok) return setItem(item, "done", "Done");
      if (done.status === 409 && data.received === undefined) return setItem(item, "duplicate", data.error || "Already stored.");
      if (done.status === 404) item.uploadId = null;
      return setItem(item, "failed", data.error || "Upload failed. Retry to resume.");
    } catch (e) {
      item.finishing = false;
      if (e.name === "AbortError") renderQueue(); // paused or cancelled: the state was already set
      else setItem(item, "failed", "Network error. Retry to resume.");
    } finally {
      item.ctrl = null;
    }
  }

  async function pump() {
    if (pumping) return;
    pumping = true;
    const tg = window.Telegram.WebApp;
    tg.enableClosingConfirmation?.();
    let item;
    while ((item = queue.find((u) => u.state === "waiting"))) await sendFile(item);
    pumping = false;
    tg.disableClosingConfirmation?.();
    setStatus("Upload finished.");
    reload();
  }

  function openUploads() {
    renderQueue();
    openScreen("Uploads", [queueBox]);
  }

  async function chooseUpload(files) {
    try {
      const { folders } = await (await api("/api/folders")).json();
      const pick = h("select", {}, ...[...new Set(["Root", ...folders])].map((f) => h("option", { value: f, text: f })));
      pick.value = state.path;
      let chosen = [...files];
      const list = h("div", {});
      const start = h("button", { className: "primary", text: "Start upload", on: { click: () => uploadFiles(chosen, pick.value || "Root") } });
      const draw = () => {
        list.replaceChildren(...chosen.map((f) => h("div", { className: "field" },
          h("div", { className: "label", text: `${f.name} · ${fmtSize(f.size) || "0 B"}` }),
          h("button", { text: "Remove", on: { click: () => { chosen = chosen.filter((x) => x !== f); draw(); } } }))));
        start.disabled = !chosen.length;
      };
      draw();
      openSheet("Upload to", [pick, list, start]);
    } catch (e) { showError(e); }
  }

  function uploadFiles(files, folder) {
    files.forEach((file) => {
      const tooBig = file.size > 50e6;
      queue.push({ file, folder, force: false, tooBig, uploadId: null, progress: 0, paused: false, finishing: false,
        state: tooBig ? "failed" : "waiting", note: tooBig ? "Over 50 MB. Send it in the chat." : "Waiting" });
    });
    openUploads();
    pump();
  }

  function openShareSheet(target) {
    const out = h("div", { className: "info" });
    const options = [["1", 1, "1 Hour"], ["24", 24, "1 Day"], ["168", 168, "7 Days"], ["once", 24, "One-time access"]];
    const radios = options.map(([value, hours, label], i) => {
      const input = h("input", { type: "radio", name: "share-expiry", value, checked: i === 1 });
      return { input, hours, once: value === "once", row: h("label", { className: "radio-row" }, input, h("span", { text: label })) };
    });
    const make = async () => {
      const choice = radios.find((r) => r.input.checked) || radios[1];
      try {
        const { url } = await postJson("/api/share", { ...target, hours: choice.hours, once: choice.once });
        const copy = () => navigator.clipboard.writeText(url).then(() => setStatus("Link copied."), () => setStatus("Select the link to copy it."));
        const send = () => window.Telegram.WebApp.openTelegramLink("https://t.me/share/url?url=" + encodeURIComponent(url));
        out.replaceChildren(h("div", { className: "share-url", text: url }),
          h("div", { className: "actions" }, h("button", { className: "primary", text: "Copy", on: { click: copy } }),
            h("button", { text: "Send", on: { click: send } })));
      } catch (e) { out.textContent = e.message; }
    };
    openSheet("Share", [
      h("div", { className: "sheet-head" }, icon("share", 26), h("b", { text: "Create share link" }),
        h("small", { text: "Set an expiry time for the link" })),
      h("div", { className: "menu radios" }, ...radios.map((r) => r.row)),
      h("div", { className: "actions" }, h("button", { className: "primary", text: "Create link", on: { click: make } }),
        h("button", { text: "Cancel", on: { click: closeSheet } })),
      out,
    ]);
  }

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
  function setAccent(hex) {
    pref("accent", accentValue(hex));
    applyAccent(hex);
    showTab("more");
  }
  function applyPrefs() {
    document.documentElement.dataset.theme = pref("theme") || "dark";
    document.documentElement.dataset.view = pref("view") || "list";
    ["text", "contrast", "motion"].forEach((k) => { document.documentElement.dataset[k] = pref(k) || "default"; });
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
      const check = await fetch(url, { headers: { Range: "bytes=0-0" } });
      if (!check.ok) throw new Error((await check.json().catch(() => ({}))).error || "Could not download. Open it in the chat.");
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
  async function showPdf(id, name) {
    try {
      setStatus("Opening PDF...");
      const { url } = await postJson("/api/stream-token", { id, download: true });
      const res = await fetch(url);
      if (!res.ok) throw new Error((await res.json().catch(() => ({}))).error || "Could not open this PDF.");
      const lib = await import("/pdf.min.mjs");
      lib.GlobalWorkerOptions.workerSrc = "/pdf.worker.min.mjs";
      const doc = await lib.getDocument({ data: await res.arrayBuffer(), isEvalSupported: false }).promise;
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
        h("button", { text: "Download", on: { click: () => download(id) } })]);
      setStatus("");
      await draw();
    } catch (e) { showError(e); }
  }

  async function openActivity(kind) {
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
      openScreen(title, rows.length ? rows : [emptyState("Nothing here yet", "Activity shows up here as you use the drive.")]);
    } catch (e) { showError(e); }
  }

  const tabTitle = (tab) => (tab === "more" ? "Settings" : tab[0].toUpperCase() + tab.slice(1));

  async function showTab(tab) {
    if (tab !== state.tab) { endSelecting(); refreshCards(); }
    state.tab = tab;
    const title = tabTitle(tab);
    document.title = tab === "home" ? "StormDrive" : `${title} · StormDrive`;
    const pageTitle = () => h("h2", { className: "page-title", text: title });
    const files = tab === "files";
    document.querySelector("header").hidden = !files;
    $("files-main").hidden = !files;
    $("view").hidden = files;
    document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
    syncBack();
    if (files) return;
    const view = $("view");
    if (tab === "more") return view.replaceChildren(pageTitle(), ...moreView());
    if (!view.children.length) view.replaceChildren(...[1, 2, 3, 4].map(() => h("div", { className: "skeleton" })));
    try {
      const data = await (await api("/api/" + tab + (tab === "recent" ? "?limit=" + recentLimit : ""))).json();
      if (state.tab !== tab) return;
      releaseThumbs();
      const out = [];
      if (tab !== "home") data.files.sort(SORTERS[listSort]);
      const stats = tab === "home" ? await (await api("/api/storage")).json() : null;
      if (state.tab !== tab) return;
      if (tab === "home") {
        const name = window.Telegram.WebApp.initDataUnsafe.user?.first_name || "";
        out.push(h("div", { className: "brand" }, h("span", { className: "brand-name", text: "StormDrive" }),
            h("button", { className: "icon-btn", "aria-label": "Settings", on: { click: () => showTab("more") } }, icon("gear", 20))),
          h("h2", { text: name ? `Hello, ${name}!` : "Hello!" }),
          h("div", { className: "info", text: "Your files, always with you." }),
          hero(stats),
          h("div", { className: "actions home-actions" },
            h("button", { className: "primary", text: "Upload", on: { click: () => { openFolder("Root"); $("upload-input").click(); } } }),
            button("New folder", async () => { await openFolder("Root"); openFolderPanel(); })),
          ...section("Pinned folders", folderButtons(data.pins), "folders"),
          ...section("Recently used folders", folderButtons(data.folders), "folders"),
          ...section("Recent files", cards(data.files), "grid"));
      } else if (tab === "recent" && recentView === "accessed") {
        const act = await (await api("/api/activity")).json();
        out.push(recentSwitch(), ...section("Accessed", cards(act.opened), "grid"));
      } else if (tab === "recent" && recentView === "uploads") {
        const { uploads } = await (await api("/api/upload-log")).json();
        const rows = uploads.length ? uploads.map(uploadRow)
          : [h("div", { className: "info", text: "No uploads yet. Files you send from here or the chat appear here." })];
        out.push(recentSwitch(), ...section("Uploads", rows, "upload-list"));
      } else if (tab === "saved") {
        const seg = h("div", { className: "segment wide", role: "tablist" },
          ...[["favs", "Favourites"], ["pins", "Pinned"]].map(([v, text]) => h("button", {
            text, className: savedView === v ? "on" : "", "aria-pressed": String(savedView === v),
            on: { click: () => { savedView = v; showTab("saved"); } } })));
        out.push(seg, ...(savedView === "pins"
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
      if (tab !== "home") view.prepend(pageTitle(), listTools(view));
    } catch (e) {
      const offline = !navigator.onLine || /fetch|network/i.test(e.message || "");
      view.replaceChildren(offline
        ? emptyState("No internet connection", "Check your connection and try again.", button("Retry", () => showTab(tab)), true)
        : emptyState("Could not load this", e.message || "Something went wrong.", button("Try again", () => showTab(tab)), true));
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
    const q = h("input", { type: "search", placeholder: "Search this list" });
    const type = h("select", {}, ...["all", "photo", "video", "document", "audio", "other"].map((v) => h("option", { value: v, text: v })));
    const sort = h("select", {}, ...["newest", "oldest", "name", "type", "modified", "largest", "smallest"].map((v) => h("option", { value: v, text: v })));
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
    api("/api/home").then((r) => r.json()).then((d) => {
      stats.replaceChildren(...[[d.count || 0, "Files"], [d.folder_count || 0, "Folders"], [fmtSize(d.size) || "0 B", "Stored"]]
        .map(([value, label]) => h("div", {}, h("b", { text: String(value) }), h("small", { text: label }))));
    }).catch(() => { /* the counts are optional */ });
    return h("div", { className: "profile" }, avatar, h("b", { text: who }),
      h("small", { text: username ? "@" + username : "Your personal cloud drive" }), stats);
  }

  // ---- About: the only page a visitor sees ----
  const CREATOR = { name: "Haris", telegram: "super_storm5", email: "sjishnuharis@gmail.com", github: "jishnuharis" };
  const ABOUT = {
    features: ["Folders, search, tags, notes and favourites", "Previews, audio and video playback, and a PDF viewer",
      "Share links that expire or work once", "Trash that keeps files for 30 days", "Daily database backups and storage analytics"],
    faq: [
      ["Where are my files kept?", "In a private Telegram group that only the owner controls. The bot keeps names, folders and tags in its own database."],
      ["Who can open the drive?", "Only the owner. Everyone else sees this page."],
      ["How large can a file be?", "Uploads here are limited to 50 MB. Send larger files to the bot in the chat."],
      ["Can I recover a deleted file?", "Yes. It stays in Trash for 30 days, unless you delete it for good."],
      ["Why am I asked to reopen it?", "Sign-in lasts one hour. Open the drive from the bot again."],
      ["Can I run my own?", "Yes. StormDrive is open source under the MIT license."],
    ],
    news: ["Clean thumbnails with a duration badge on videos, music and voice notes", "Profile card with your Telegram photo, and this About page", "Text size now scales icons and spacing",
      "Storage analytics and Timeline open in their own screens", "Smaller header and tab bar, and a new Settings tab"],
    coming: ["Downloads that work reliably outside Telegram", "Bulk selection inside Timeline", "Viewing Trash beyond 500 files"],
  };
  function aboutBody() {
    const list = (items) => h("ul", { className: "about-card" }, ...items.map((t) => h("li", { text: t })));
    const tgApp = window.Telegram.WebApp;
    const copyEmail = async (e) => {
      const label = e.currentTarget.querySelector("span:not(.ico)");
      try { await navigator.clipboard.writeText(CREATOR.email); label.textContent = "Email copied"; }
      catch (err) { label.textContent = CREATOR.email; }
    };
    return [
      h("div", { className: "about-hero" }, icon("cloud", 40), h("b", { text: "StormDrive" }),
        h("p", { text: "A private cloud drive that stores your files in your own Telegram archive." })),
      h("h3", { text: "What it does" }), list(ABOUT.features),
      h("h3", { text: "Questions" }),
      h("div", { className: "menu faq" }, ...ABOUT.faq.map(([q, a]) => h("details", {}, h("summary", { text: q }), h("p", { text: a })))),
      h("h3", { text: "What’s new" }), list(ABOUT.news),
      h("h3", { text: "What’s coming" }), list(ABOUT.coming),
      h("h3", { text: "About the creator" }),
      h("div", { className: "about-card creator" }, h("b", { text: CREATOR.name }),
        h("small", { text: `@${CREATOR.telegram}` }), h("small", { text: CREATOR.email })),
      h("div", { className: "menu" },
        menuRow("share", "Message on Telegram", () => tgApp.openTelegramLink(`https://t.me/${CREATOR.telegram}`)),
        menuRow("copy", "Copy email address", copyEmail),
        menuRow("link", "Source code on GitHub", () => tgApp.openLink(`https://github.com/${CREATOR.github}/stormdrive`))),
    ];
  }
  const openAbout = () => openScreen("About StormDrive", aboutBody());

  let guest = false;
  function showGuest() {
    guest = true;
    document.body.classList.add("guest");
    openAbout();
    $("screen-body").append(h("div", { className: "info", text: "Is this your drive? Close it and reopen it from your bot." }));
  }

  function moreView() {
    const user = window.Telegram.WebApp.initDataUnsafe.user || {};
    const who = [user.first_name, user.last_name].filter(Boolean).join(" ") || "StormDrive";
    const profile = profileCard(who, user.username);
    const set = (key, value) => { pref(key, value); applyPrefs(); showTab("more"); };
    const toggle = (key, a, b) => () => set(key, pref(key) === a ? b : a);
    const flip = (label, key, on, off, fallback) => {
      const active = (pref(key) || fallback) === on;
      return h("button", { className: "setting", role: "switch", "aria-checked": String(active), on: { click: () => set(key, active ? off : on) } },
        h("span", { text: label }), h("span", { className: "switch" }));
    };
    const current = pref("theme") || "dark";
    const accent = accentValue(pref("accent"));
    const accentRow = h("div", { className: "setting" }, h("span", { text: "Accent colour" }), h("div", { className: "swatches" },
      ...ACCENT_PRESETS.map(([name, hex]) => h("button", {
        className: "swatch", title: name, "aria-label": name + " accent", "aria-pressed": String(hex === accent),
        style: `background:${hex}`, on: { click: () => setAccent(hex) },
      })),
      h("input", { type: "color", className: "swatch-custom", value: accent, title: "Custom colour",
        "aria-label": "Custom accent colour", on: { change: (e) => setAccent(e.target.value) } })));
    const themes = h("div", { className: "setting" }, h("span", { text: "Theme" }), h("div", { className: "segment" },
      ...[["system", "Auto"], ["light", "Light"], ["dark", "Dark"]].map(([v, text]) =>
        h("button", { text, className: v === current ? "on" : "", "aria-pressed": String(v === current), on: { click: () => set("theme", v) } }))));
    const segment = (label, key, options, fallback) => {
      const now = pref(key) || fallback;
      return h("div", { className: "setting" }, h("span", { text: label }), h("div", { className: "segment" },
        ...options.map(([v, text]) => h("button", { text, className: v === now ? "on" : "", "aria-pressed": String(v === now), on: { click: () => set(key, v) } }))));
    };
    const order = h("select", { "aria-label": "Default sort" },
      ...[...$("sort").options].map((o) => h("option", { value: o.value, text: o.text })));
    order.value = state.sort;
    order.addEventListener("change", () => { pref("sort", order.value); applySort(); loadFolder(state.path); });
    const clearStored = (label, key, done) => menuRow("trash", label, () => {
      try { localStorage.removeItem(key); } catch (e) { /* nothing to clear */ }
      setStatus(done);
    });
    return [
      profile,
      ...section("Manage", [menuRow("trash", "Trash", openTrash), menuRow("link", "Shared links", openShares),
        menuRow("copy", "Duplicate cleaner", openDuplicates), menuRow("folder", "All folders", openFolders), menuRow("recent", "Timeline", () => openTimeline())], "menu"),
      ...section("Storage", [menuRow("chart", "Storage analytics", () => openStorage()), menuRow("sliders", "Largest folders", openLargest), menuRow("recent", "Recently opened", () => openActivity("opened")), menuRow("download", "Download history", openDownloads), menuRow("cloud", "Backup status", openBackup)], "menu"),
      ...section("Appearance", [themes, accentRow,
        segment("Text size", "text", [["small", "Small"], ["default", "Medium"], ["large", "Large"]], "default"),
        flip("Grid layout", "view", "grid", "list", "list"),
        flip("High contrast", "contrast", "high", "default", "default"),
        flip("Reduce motion", "motion", "reduced", "default", "default")], "menu"),
      ...section("Behaviour", [
        segment("Start screen", "start", [["home", "Home"], ["files", "Files"]], "home"),
        h("div", { className: "setting" }, h("span", { text: "Default sort" }), order),
        flip("Show thumbnails", "thumbs", "on", "off", "on"),
        flip("Ask before Trash", "confirm", "on", "off", "on"),
        flip("Play next track", "autonext", "on", "off", "on"),
        flip("Haptics", "haptics", "on", "off", "on"),
        button("Reset preferences", () => {
          pref("accent", DEFAULT_ACCENT); pref("searches", "[]"); drawHistory();
          [["theme", "system"], ["view", "list"], ["sort", "newest"], ["start", "home"], ["thumbs", "on"], ["confirm", "on"], ["autonext", "on"], ["haptics", "on"], ["text", "default"], ["contrast", "default"], ["motion", "default"]]
            .forEach(([k, v]) => pref(k, v));
          applyPrefs(); applySort(); loadFolder(state.path); showTab("more");
        })], "menu"),
      ...section("Privacy", [clearStored("Clear recent searches", "searches", "Recent searches cleared."),
        clearStored("Clear download history", "downloads", "Download history cleared.")], "menu"),
      h("div", { className: "menu" }, menuRow("info", "About StormDrive", openAbout)),
      h("div", { className: "info", text: "Back up and restore in the bot chat." }),
    ];
  }

  async function openDuplicates() {
    try {
      const { groups } = await (await api("/api/duplicates")).json();
      const boxes = [];
      const sets = [];
      const rows = groups.flatMap((g) => [h("h3", { text: `${g[0].name} · ${g.length} copies` }),
        ...g.map((f, i) => {
          const box = h("input", { type: "checkbox" });
          box.checked = i > 0;
          boxes.push([box, f]);
          (sets[g[0].id] ||= []).push(box);
          const thumb = h("div", { className: "thumb dup-thumb", "data-type": f.type }, icon(f.type, 20));
          loadThumb(f.id, thumb);
          return h("label", { className: "dup-row" }, box, thumb,
            h("span", { className: "dup-meta" }, h("b", { text: f.name }), h("small", { text: `${f.folder} · ${fmtSize(f.size) || "size unknown"}` })));
        })]);
      const clean = async () => {
        const chosen = boxes.filter(([b]) => b.checked).map(([, f]) => f);
        if (!chosen.length) return;
        if (Object.values(sets).some((set) => set.every((b) => b.checked))) {
          await confirmBox("Untick at least one copy of each file, so one is kept.");
          return;
        }
        const list = chosen.slice(0, 8).map((f) => `${f.folder}/${f.name}`).join("\n");
        if (!(await confirmBox(`Move ${chosen.length} ticked file(s) to Trash?\n${list}`.slice(0, 250)))) return;
        try {
          await inBatches("/api/trash", chosen.map((f) => f.id));
          openDuplicates();
        } catch (e) { showError(e); }
      };
      const total = h("div", { className: "info" });
      const count = () => {
        const chosen = boxes.filter(([b]) => b.checked);
        total.textContent = `${chosen.length} ticked · ${fmtSize(chosen.reduce((n, [, f]) => n + (f.size || 0), 0)) || "0 B"}`;
      };
      const keep = (newest) => () => {
        groups.forEach((g) => {
          const kept = [...g].sort((a, b) => String(a.stored_at).localeCompare(String(b.stored_at)))[newest ? g.length - 1 : 0];
          boxes.filter(([, f]) => g.includes(f)).forEach(([b, f]) => { b.checked = f !== kept; });
        });
        count();
      };
      boxes.forEach(([b]) => b.addEventListener("change", count));
      count();
      openScreen("Duplicate cleaner", rows.length ? [h("p", { className: "info", text: "Ticked copies go to Trash. Keep one." }), total,
        h("div", { className: "actions" }, button("Keep original", keep(false)), button("Keep newest", keep(true))),
        ...rows, h("button", { className: "primary", text: "Remove duplicates", on: { click: clean } })]
        : [emptyState("No duplicates found", "Every file in your drive is unique.")]);
    } catch (e) { showError(e); }
  }

  async function bulk(action, extra) {
    try {
      if (action === "rename") await postJson("/api/bulk", { action, ids: [...state.picked], ...extra });
      else await inBatches("/api/bulk", [...state.picked], { action, ...extra });
      closeSheet(); endSelecting(); refreshCards(); reload();
    } catch (e) { showError(e); closeSheet(); }
  }
  $("all-btn").addEventListener("click", () => {
    const root = state.tab === "files" ? $("files") : $("view");
    root.querySelectorAll(".file:not([hidden])").forEach((c) => state.picked.add(Number(c.dataset.id)));
    refreshCards(); updateBar();
  });
  $("fav-btn").addEventListener("click", () => state.picked.size && bulk("favourite"));
  $("rename-btn").addEventListener("click", () => {
    if (!state.picked.size) return;
    const input = h("input", { placeholder: "New name (numbered if several)" });
    openSheet("Rename", [input, button("Rename", () => bulk("rename", { name: input.value }))]);
  });
  $("copy-btn").addEventListener("click", async () => {
    if (!state.picked.size) return;
    try {
      const { folders } = await (await api("/api/folders")).json();
      openSheet("Copy to", folders.map((f) => button(f, () => bulk("copy", { dest: f }))));
    } catch (e) { showError(e); }
  });

  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  document.addEventListener("dragover", (e) => e.preventDefault());
  document.addEventListener("drop", (e) => {
    e.preventDefault();
    const dropped = [...(e.dataTransfer?.files || [])];
    if (dropped.length && !guest) chooseUpload(dropped);
  });

  // ---- wiring ----
  window.Telegram.WebApp.MainButton?.onClick(openPicker);
  const back = window.Telegram.WebApp.BackButton;
  const overlays = () => ["picker", "sheet", "screen"].filter((id) => !$(id).hidden);
  const syncBack = () => {
    if (!back) return;
    if (guest) return back.hide();
    if (overlays().length || state.selecting || (state.tab && state.tab !== "home")) back.show(); else back.hide();
  };
  // Closes the topmost layer: a picker or sheet first, then a full-page screen.
  function closeTop(open) {
    if (open === "sheet") closeSheet();
    else if (open === "screen") goBack();
    else if (open) $(open).hidden = true;
  }
  back?.onClick(() => {
    const open = overlays()[0];
    if (open) closeTop(open);
    else if (state.selecting) { endSelecting(); refreshCards(); }
    else if (state.tab === "files" && state.mode === "search") clearSearch();
    else if (state.tab === "files" && state.path !== "Root") loadFolder(parentOf(state.path));
    else showTab("home");
  });
  const watcher = new MutationObserver(syncBack);
  ["picker", "sheet", "screen", "view", "bar"].forEach((id) => watcher.observe($(id), { attributes: true, attributeFilter: ["hidden"] }));
  document.addEventListener("keydown", (e) => {
    const open = overlays()[0];
    if (e.key === "Escape") {
      if (open) closeTop(open);
      else if (state.selecting) { endSelecting(); refreshCards(); }
    } else if ((e.key === "ArrowLeft" || e.key === "ArrowRight") && open === "screen" && viewStep) {
      viewStep(e.key === "ArrowLeft" ? -1 : 1);
    } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "a" && state.selecting && !open
        && !/^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) {
      e.preventDefault();
      $("all-btn").click();
    }
  });
  $("screen-back").addEventListener("click", goBack);
  $("refresh-btn").addEventListener("click", reload);
  $("pin-btn").addEventListener("click", togglePin);
  $("share-folder-btn").addEventListener("click", () => {
    if (state.path === "Root") setStatus("Open a folder to share it.");
    else openShareSheet({ path: state.path });
  });
  $("upload-btn").addEventListener("click", () => $("upload-input").click());
  $("upload-input").addEventListener("change", () => {
    const files = [...$("upload-input").files];
    $("upload-input").value = "";
    if (files.length) chooseUpload(files);
  });
  $("up").addEventListener("click", () => {
    if (state.mode === "search") clearSearch();
    else if (state.path !== "Root") loadFolder(parentOf(state.path));
  });
  pullToRefresh();
  Object.assign(ICONS, {
    sliders: "M4 7h10m4 0h2M4 17h2m4 0h10M16 5v4M8 15v4", dots: "M12 5h.01M12 12h.01M12 19h.01", back: "M15 5l-7 7 7 7",
  });
  [["filters-btn", "sliders"], ["tools-btn", "dots"], ["up", "back"]].forEach(([id, name]) => $(id).replaceChildren(icon(name, 20)));
  // One dock above the tabs, so the player, selection bars and messages never overlap.
  const dock = h("div", { className: "dock" });
  dock.append($("bar"), $("folder-bar"), $("mini"));
  document.body.append(dock);
  new ResizeObserver(() => document.documentElement.style.setProperty("--dock", `${dock.offsetHeight}px`)).observe(dock);
  // The class, not a :has() selector, hides the tabs while the sheet is open: older WebViews lack :has().
  function setToolsOpen(open) {
    $("folder-tools").hidden = !open;
    document.body.classList.toggle("tools-open", open);
    $("tools-btn").setAttribute("aria-expanded", String(open));
  }
  document.addEventListener("click", (e) => {
    const sheet = $("folder-tools");
    if (sheet.hidden || e.target.closest("#tools-btn") || (e.target.closest("#folder-tools") && !e.target.closest("button"))) return;
    setToolsOpen(false);
  });
  $("folder-pin").addEventListener("click", () => actOnFolders("/api/pin"));
  $("folder-trash").addEventListener("click", () => actOnFolders("/api/folder/trash", "Move these folders and everything in them to Trash?"));
  $("folder-cancel").addEventListener("click", clearFolders);
  $("tabs").addEventListener("click", clearFolders);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") clearFolders(); });
  Object.assign(ICONS, {
    play: "M8 5l11 7-11 7z", share: "M12 15V4m-4 4l4-4 4 4M5 13v7h14v-7",
    download: "M12 4v11m-4-4l4 4 4-4M5 20h14", star: "M12 4l2.4 5 5.6.7-4 3.8 1 5.5-5-2.7-5 2.7 1-5.5-4-3.8 5.6-.7z",
  });
  syncToolbar();
  $("tools-btn").addEventListener("click", () => setToolsOpen($("folder-tools").hidden));
  $("sort").addEventListener("change", () => { state.sort = $("sort").value; reload(); });
  $("q").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(searchNow, 300);
  });
  const recent = () => { try { return JSON.parse(pref("searches")) || []; } catch (e) { return []; } };
  const suggest = h("div", { className: "menu suggest", hidden: "" });
  suggest.hidden = true;
  $("q").closest(".row").after(suggest);
  let folderPaths = [];
  const drawHistory = () => {
    const typed = $("q").value.trim().toLowerCase();
    const item = (text, run) => h("button", { text, on: { pointerdown: (e) => e.preventDefault(), click: run } });
    const rows = recent().filter((v) => v.toLowerCase().includes(typed))
      .map((v) => item(v, () => { $("q").value = v; searchNow(); $("q").blur(); }));
    if (typed) rows.push(...folderPaths.filter((p) => p !== "Root" && p.split("/").pop().toLowerCase().includes(typed)).slice(0, 4)
      .map((p) => item("Folder: " + p.split("/").slice(1).join(" › "), () => { $("q").value = ""; $("q").blur(); loadFolder(p); })));
    else if (rows.length) rows.push(item("Clear recent searches", () => { pref("searches", "[]"); drawHistory(); }));
    suggest.replaceChildren(...rows);
    suggest.hidden = !rows.length || document.activeElement !== $("q");
  };
  $("q").addEventListener("focus", async () => {
    drawHistory();
    try { folderPaths = (await (await api("/api/folders")).json()).folders; drawHistory(); } catch (e) { /* suggestions are optional */ }
  });
  $("q").addEventListener("input", drawHistory);
  $("q").addEventListener("blur", () => { suggest.hidden = true; });
  $("q").addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    const q = e.target.value.trim();
    if (q) { pref("searches", JSON.stringify([q, ...recent().filter((v) => v !== q)].slice(0, 6))); drawHistory(); }
    searchNow();
    e.target.blur();
  });
  $("filters-btn").addEventListener("click", openFilters);
  document.querySelectorAll("#chips .chip").forEach((chip) => {
    chip.addEventListener("click", () => {
      state.filter = chip.dataset.filter;
      document.querySelectorAll("#chips .chip").forEach((c) => c.classList.toggle("on", c === chip));
      reload();
    });
  });
  $("more").addEventListener("click", loadMore);
  $("select-toggle").addEventListener("click", () => {
    if (state.selecting) endSelecting(); else { state.selecting = true; state.picked = new Set(); }
    refreshCards();
  });
  $("cancel-btn").addEventListener("click", () => { endSelecting(); refreshCards(); });
  $("move-btn").addEventListener("click", openPicker);
  $("trash-btn").addEventListener("click", trashPicked);
  $("picker-close").addEventListener("click", () => {
    $("picker").hidden = true;
    if (!state.selecting) state.picked = new Set();
  });
  $("folder-btn").addEventListener("click", openFolderPanel);

  function applySort() {
    state.sort = pref("sort") || "newest";
    $("sort").value = state.sort;
  }
  applyPrefs();
  applySort();
  updateBar();
  async function boot() {
    try { await api("/api/me"); }
    catch (e) { if (e.message === SESSION_MSG) return showGuest(); /* offline: the views offer a retry */ }
    loadFolder("Root");
    showTab(pref("start") === "files" ? "files" : "home");
  }
  if (!initData) showGuest();
  else boot();
})();
