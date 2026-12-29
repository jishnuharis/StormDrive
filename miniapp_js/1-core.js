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
  const thumbCache = new Map();  // file id -> object URL, so a redrawn list shows its pictures at once
  const pageCache = new Map(), folderCache = new Map();  // what each page and folder last showed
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
    cut: "M6 9a3 3 0 100-6 3 3 0 000 6zM6 21a3 3 0 100-6 3 3 0 000 6zM20 4L8.500 15.500M14 14l6 6M8.500 8.500L12 12",
    paste: "M9 4h6v3H9zM9 5H5v16h14V5h-4", close: "M6 6l12 12M18 6L6 18",
    pin: "M9 3h6l-1 6 3 4H7l3-4zM12 13v8", unpin: "M9 3h6l-1 6 3 4H7l3-4zM12 13v8M4 4l16 16",
    star: "M12 3l2.8 5.7 6.2.9-4.500 4.400 1.1 6.2L12 17.300 6.400 20.200l1.1-6.200L3 9.600l6.200-.900z",
    share: "M12 15V3M8 7l4-4 4 4M5 12v8h14v-8", edit: "M4 20h4L19 9l-4-4L4 16zM13 7l4 4",
    checkall: "M4 4h16v16H4zM8 12l3 3 5-6", uncheck: "M4 4h16v16H4z", invert: "M4 4h16v16H4zM4 20L20 4",
    home: "M3 11l9-8 9 8M5 10v10h14V10", files: "M3 6h6l2 3h10v11H3z", recent: "M12 3a9 9 0 100 18 9 9 0 000-18M12 7v5l3 3",
    saved: "M6 3h12v18l-6-4-6 4z", more: "M5 12h.01M12 12h.01M19 12h.01", upload: "M12 17V5M6 11l6-6 6 6M5 20h14",
    photo: "M4 5h16v14H4zM4 16l5-5 4 4 3-3 4 4", video: "M3 6h13v12H3zM16 10l5-3v10l-5-3", audio: "M9 18V5l11-2v13M9 18a3 3 0 11-6 0 3 3 0 016 0M20 16a3 3 0 11-6 0 3 3 0 016 0",
    document: "M6 3h8l4 4v14H6zM14 3v5h4M9 13h6M9 17h6",
    trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13", folder: "M3 6h6l2 3h10v11H3z", chart: "M4 20V10M10 20V4M16 20v-7M22 20H2",
    link: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1",
    user: "M12 12a4 4 0 100-8 4 4 0 000 8M4 21a8 8 0 0116 0", cloud: "M7 18a5 5 0 010-10 6 6 0 0111.5 1.5A4 4 0 0118 18z",
    copy: "M9 9h11v11H9zM4 15V4h11", info: "M12 16v-5M12 8h.01M12 3a9 9 0 100 18 9 9 0 000-18",
    restore: "M4 12a8 8 0 108-8 8 8 0 00-6 2.7L4 9M4 4v5h5", forward: "M9 5l7 7-7 7", pause: "M8 5v14M16 5v14",
    prev: "M6 5v14M18 5L9 12l9 7z", next: "M18 5v14M6 5l9 7-9 7z",
    rewind: "M3 12a9 9 0 1 0 2.6-6.4M3 4v5h5", forward10: "M21 12a9 9 0 1 1-2.6-6.4M21 4v5h-5",
    repeat: "M17 2l4 4-4 4M3 11V9a4 4 0 014-4h14M7 22l-4-4 4-4M21 13v2a4 4 0 01-4 4H3",
    "exit-fullscreen": "M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5",
    mute: "M4 9h4l5-4v14l-5-4H4zM17 9l5 6M22 9l-5 6",
    refresh: "M4 4v6h6M20 20v-6h-6M5 15a8 8 0 0013 2M19 9a8 8 0 00-13-2", pin: "M9 4h6l-1 6 3 3H7l3-3zM12 13v8",
    sound: "M4 9h4l5-4v14l-5-4H4zM16 9a4 4 0 010 6", expand: "M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5",
    gear: "M12 15a3 3 0 100-6 3 3 0 000 6zM10.3 2.5h3.4l.5 2.4 1.7.7 2.1-1.3 2.4 2.4-1.3 2.1.7 1.7 2.4.5v3.4l-2.4.5-.7 1.7 1.3 2.1-2.4 2.4-2.1-1.3-1.7.7-.5 2.4h-3.4l-.5-2.4-1.7-.7-2.1 1.3-2.4-2.4 1.3-2.1-.7-1.7-2.4-.5v-3.4l2.4-.5.7-1.7-1.3-2.1 2.4-2.4 2.1 1.3 1.7-.7z",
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
  function folderTile(name, detail, open, style = {}) {
    const tile = h("button", { className: "folder", on: { click: open } },
      icon(style.icon || "folder"), h("span", { text: name }), h("small", { text: detail }),
      style.pinned ? h("span", { className: "badge", title: "Pinned" }, icon("pin", 14)) : "");
    paintTone(tile, style.color);
    return tile;
  }
  // A preset colour is a class. A custom "#rrggbb" sets --tone through the CSSOM, which the CSP allows.
  function paintTone(node, color) {
    if (!color) return;
    const custom = color.startsWith("#");
    node.classList.add("tone-" + (custom ? "custom" : color));
    if (custom) node.style.setProperty("--tone", color);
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
      const error = new Error(message);
      error.status = res.status;  // callers can tell a duplicate (409) from other failures
      throw error;
    }
    return res;
  }

  async function postJson(url, body) {
    // A change makes the saved copies wrong. A stream token changes nothing.
    if (url !== "/api/stream-token") { pageCache.clear(); folderCache.clear(); offlineSyncSoon(); }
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
    const inline = !text || /^(Loading|Nothing|Searching|No matches)/.test(text);
    if (!inline) toast(text);
    const box = $("status");
    box.textContent = inline ? text : "";
    box.hidden = !box.textContent;
    box.classList.toggle("loading", /^Loading/.test(box.textContent));
    if (box.textContent === "No matches.") {
      box.replaceChildren(emptyState("No matches", "Try a different word or filter.", button("Clear search", () => {
        $("q").value = ""; $("q").dispatchEvent(new Event("input")); })));
    } else if (box.textContent === "Nothing here yet." && state.mode === "folder") {
      const chip = document.querySelector(".chip.on");
      if (chip && chip.dataset.filter !== "all") {
        box.replaceChildren(emptyState(`No ${chip.textContent.toLowerCase()} here`, "This folder has none of this type.",
          button("Show all", () => document.querySelector('.chip[data-filter="all"]').click())));
      } else {
        const card = emptyState("This folder is empty", "Upload a file or create a folder.",
          h("button", { className: "primary", text: "Upload", on: { click: () => $("upload-input").click() } }));
        card.append(button("New folder", newFolder));
        box.replaceChildren(card);
      }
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
      const on = state.picked.has(Number(card.dataset.id));
      card.classList.toggle("picked", on);
      if (state.selecting) card.setAttribute("aria-pressed", String(on));
      else card.removeAttribute("aria-pressed");
    });
    updateBar();
  }

  // ---- sheets (the panel that slides up over the drive) ----
  // Ends the media in the given elements. Audio that is still playing moves to the bar above the tabs.
  function releaseMedia(selector) {
    document.querySelectorAll(selector).forEach((v) => {
      if (v.tagName === "AUDIO" && !v.paused && !v.ended) return showMini(v);
      killMedia(v);
    });
  }
  // Used when a screen is replaced or closed: whatever is playing stops for good.
  function stopMedia() {
    viewSeq++;
    viewStep = null;
    releaseMedia("#sheet video, #sheet audio, #screen video, #screen audio");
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
    // A sheet (File info, for one) opens over a viewer without ending its video: the video is only paused.
    releaseMedia("#sheet video, #sheet audio");
    document.querySelectorAll("#screen video").forEach((v) => v.pause());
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
    releaseMedia("#sheet video, #sheet audio");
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
    exitAllFill();
    stopMedia();
    up();
  }

  function closeScreen() {
    screenUp = screenList = null;
    onList = false;
    exitAllFill();
    stopMedia();
    $("screen").hidden = true;
    $("screen-body").replaceChildren();
    document.body.classList.remove("screen-open");
    const tab = state.tab || "home";
    document.title = tab === "home" ? "StormDrive" : `${tabTitle(tab)} · StormDrive`;
    syncBack();
  }

