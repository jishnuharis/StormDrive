// StormDrive Mini App. Plain script: no inline code, so the page's Content-Security-Policy stays strict.
(function () {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) { tg.ready(); tg.expand(); }
  const initData = tg ? tg.initData : "";
  const SESSION_MSG = "This drive opens only for its owner, from the bot in Telegram. If it has been open for an hour, reopen it from the bot.";
  const LONG_PRESS_MS = 450;

  const state = {
    mode: "folder",      // "folder", "search" or "timeline"
    path: "Root",
    query: "",
    key: "",             // timeline period key, such as "t", "w" or "m:2026-12"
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
      else if (key === "value") node.value = value;
      else if (key === "checked") node.checked = !!value;
      else if (key === "className") node.className = value;
      else node.setAttribute(key, value);
    });
    children.flat().forEach((c) => { if (c != null) node.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return node;
  }

  function buzz() {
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

  function setStatus(text) {
    $("status").textContent = text;
    $("status").hidden = !text;
  }

  function showError(e) { setStatus(e.message || "Something went wrong."); }

  function releaseThumbs() {
    thumbUrls.forEach((u) => URL.revokeObjectURL(u));
    thumbUrls = [];
  }

  function updateBar() {
    $("bar").hidden = !state.selecting;
    $("picked").textContent = state.picked.size + " selected";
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
  function openSheet(title, children) {
    const box = $("sheet-box");
    box.innerHTML = "";
    box.appendChild(h("h3", { text: title }));
    children.forEach((c) => box.appendChild(c));
    box.appendChild(h("div", { className: "actions" },
      h("button", { text: "Close", on: { click: closeSheet } })));
    $("sheet").hidden = false;
  }

  function closeSheet() {
    document.querySelectorAll("#sheet video").forEach((v) => v.pause());
    $("sheet").hidden = true;
  }

  // ---- drive view ----
  function renderCrumb() {
    const box = $("crumb");
    box.innerHTML = "";
    if (state.mode === "search") {
      box.appendChild(h("button", { text: `Search: ${state.query}` }));
      return;
    }
    if (state.mode === "timeline") {
      box.appendChild(h("button", { text: "Timeline", on: { click: openTimeline } }));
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
    folders.forEach((f) => {
      fl.appendChild(h("button", {
        className: "folder", text: `📁 ${f.name} (${f.count})`,
        on: { click: () => loadFolder(f.path) },
      }));
    });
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

  function fileCard(f) {
    const card = h("button", { className: "file" + (state.picked.has(f.id) ? " picked" : ""), "data-id": f.id });
    const thumb = h("div", { className: "thumb", text: f.type });
    const tick = h("span", { className: "tick", text: "✓" });
    const sub = [fmtSize(f.size), f.tags && f.tags.length ? "#" + f.tags[0] : ""].filter(Boolean).join("  ");
    card.append(thumb, tick, h("div", { className: "meta", text: f.name }), h("div", { className: "meta sub", text: sub }));

    card.addEventListener("pointerdown", () => {
      clearTimeout(pressTimer);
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
      openFilePanel(f.id);
    });
    loadThumb(f.id, thumb);
    return card;
  }

  function togglePick(id) {
    if (state.picked.has(id)) state.picked.delete(id); else state.picked.add(id);
    buzz();
  }

  async function loadThumb(id, holder) {
    try {
      const res = await api(`/api/thumb/${id}`);
      const url = URL.createObjectURL(await res.blob());
      thumbUrls.push(url);
      holder.textContent = "";
      holder.appendChild(h("img", { src: url, alt: "" }));
    } catch (e) { /* keep the type label */ }
  }

  function listParams(offset) {
    return `sort=${state.sort}&type=${state.filter}&offset=${offset}`;
  }

  async function loadFolder(path) {
    if (state.path !== path || state.mode !== "folder") endSelecting();
    state.mode = "folder";
    state.path = path;
    state.query = "";
    state.offset = 0;
    $("q").value = "";
    setStatus("Loading...");
    try {
      const res = await api(`/api/folder?path=${encodeURIComponent(path)}&${listParams(0)}`);
      const data = await res.json();
      renderCrumb();
      renderFolders(data.folders);
      $("files-title").textContent = `${data.total} file(s)`;
      state.hasMore = data.has_more;
      state.offset = data.files.length;
      renderFiles(data.files, true);
      setStatus(data.folders.length || data.files.length ? "" : "Nothing here yet.");
    } catch (e) { showError(e); }
  }

  async function runSearch(q) {
    if (state.mode !== "search" || state.query !== q) endSelecting();
    state.mode = "search";
    state.query = q;
    state.offset = 0;
    setStatus("Searching...");
    try {
      const res = await api(`/api/search?q=${encodeURIComponent(q)}&${listParams(0)}`);
      const data = await res.json();
      renderCrumb();
      renderFolders([]);
      $("files-title").textContent = `${data.total} match(es)`;
      state.hasMore = data.has_more;
      state.offset = data.files.length;
      renderFiles(data.files, true);
      setStatus(data.files.length ? "" : "No matches.");
    } catch (e) { showError(e); }
  }

  async function loadMore() {
    const base = state.mode === "search"
      ? `/api/search?q=${encodeURIComponent(state.query)}`
      : state.mode === "timeline"
        ? `/api/timeline/files?key=${encodeURIComponent(state.key)}`
        : `/api/folder?path=${encodeURIComponent(state.path)}`;
    try {
      const res = await api(`${base}&${listParams(state.offset)}`);
      const data = await res.json();
      state.hasMore = data.has_more;
      state.offset += data.files.length;
      renderFiles(data.files, false);
    } catch (e) { showError(e); }
  }

  function reload() {
    if (state.mode === "search") runSearch(state.query);
    else if (state.mode === "timeline") showPeriod(state.key);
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
          const on = favBtn.textContent.startsWith("☆");
          await postJson("/api/favourite", { id, on });
          favBtn.textContent = on ? "★ Favourite" : "☆ Favourite";
          reload();
        } catch (e) { showError(e); }
      });

      openSheet(f.type + " file", [
        h("div", { className: "info" },
          `${fmtSize(f.size) || "size unknown"} · stored ${String(f.stored_at || "").slice(0, 10)} · in ${f.folder.split("/").join(" › ")}`),
        h("div", { className: "field" }, nameInput, h("button", { text: "Save name", on: { click: saveName } })),
        h("div", { className: "field" }, tagInput, h("button", { text: "Save tags", on: { click: saveTags } })),
        h("div", { className: "field" }, noteInput),
        h("div", { className: "field" }, h("button", { text: "Save note", on: { click: saveNote } }), favBtn),
        h("div", { className: "actions" },
          f.type === "photo" || f.type === "image"
            ? h("button", { text: "Preview", on: { click: () => showPreview(id) } }) : null,
          f.type === "video"
            ? h("button", { text: "Play", on: { click: () => playVideo(id) } }) : null,
          h("button", { text: "Open in chat", on: { click: () => openFile(id) } }),
          h("button", { text: "Move", on: { click: () => { closeSheet(); state.selecting = true; state.picked = new Set([id]); updateBar(); refreshCards(); openPicker(); } } }),
          h("button", { className: "danger", text: "Trash", on: { click: () => trashOne(id) } })),
      ]);
    } catch (e) { showError(e); }
  }

  async function showPreview(id) {
    try {
      const res = await api(`/api/preview/${id}`);
      const url = URL.createObjectURL(await res.blob());
      openSheet("Preview", [h("img", { className: "preview", src: url, alt: "" })]);
    } catch (e) { showError(e); }
  }

  async function playVideo(id) {
    try {
      const data = await postJson("/api/stream-token", { id });
      // Check the link first, so a too-large video shows its message instead of a blank player.
      const check = await fetch(data.url, { headers: { Range: "bytes=0-0" } });
      if (!check.ok) {
        let message = "This video cannot be played here.";
        try { message = (await check.json()).error || message; } catch (e) { /* not JSON */ }
        throw new Error(message);
      }
      openSheet("Video", [h("video", { className: "preview", controls: "", preload: "metadata", src: data.url })]);
    } catch (e) { showError(e); }
  }

  async function trashOne(id) {
    if (!(await confirmBox("Move this file to Trash? It stays there for 30 days."))) return;
    try {
      await postJson("/api/trash", { ids: [id] });
      closeSheet();
      setStatus("Moved to Trash.");
      reload();
    } catch (e) { showError(e); }
  }

  // ---- selection actions ----
  async function trashPicked() {
    const ids = Array.from(state.picked);
    if (!ids.length) return;
    if (!(await confirmBox(`Move ${ids.length} file(s) to Trash? They stay there for 30 days.`))) return;
    try {
      const data = await postJson("/api/trash", { ids });
      endSelecting();
      setStatus(`Moved ${data.trashed} file(s) to Trash.`);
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
      const data = await postJson("/api/move", { ids, dest });
      $("picker").hidden = true;
      endSelecting();
      setStatus(`Moved ${data.moved} file(s).`);
      reload();
    } catch (e) { $("picker").hidden = true; showError(e); }
  }

  // ---- folder actions ----
  function openFolderPanel() {
    if (state.mode !== "folder") { setStatus("Open a folder first."); return; }
    const path = state.path;
    const newInput = h("input", { placeholder: "New folder name", maxlength: "200" });
    const children = [
      h("div", { className: "info" }, `Current folder: ${path.split("/").join(" › ")}`),
      h("div", { className: "field" }, newInput,
        h("button", { text: "Create", on: { click: async () => {
          try {
            const data = await postJson("/api/folder/create", { parent: path, name: newInput.value });
            closeSheet();
            setStatus(`Created ${data.path.split("/").pop()}.`);
            loadFolder(data.path);
          } catch (e) { showError(e); }
        } } })),
    ];
    if (path !== "Root") {
      const renameInput = h("input", { value: path.split("/").pop(), maxlength: "200" });
      children.push(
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

  function parentOf(path) {
    return path.split("/").slice(0, -1).join("/") || "Root";
  }

  // ---- Trash ----
  async function openTrash() {
    try {
      const res = await api("/api/trash");
      const data = await res.json();
      const rows = data.files.length
        ? data.files.map((f) => h("div", { className: "listrow" },
            h("div", { className: "label", text: `${f.name} (${f.folder.split("/").join(" › ")})` }),
            h("button", { text: "Restore", on: { click: async () => {
              try {
                await postJson("/api/restore", { ids: [f.id] });
                openTrash();
                reload();
              } catch (e) { showError(e); }
            } } })))
        : [h("div", { className: "info", text: "Trash is empty." })];
      openSheet("Trash (kept for 30 days)", rows);
    } catch (e) { showError(e); }
  }

  // ---- timeline and storage ----
  async function openTimeline() {
    try {
      const res = await api("/api/timeline");
      const data = await res.json();
      const buttons = data.quick.concat(data.months).map((p) => h("button", {
        className: "folder", text: `${p.label} (${p.count})`,
        on: { click: () => showPeriod(p.key) },
      }));
      openSheet("Timeline", [h("div", { className: "folders" }, buttons)]);
    } catch (e) { showError(e); }
  }

  async function showPeriod(key) {
    closeSheet();
    if (state.mode !== "timeline" || state.key !== key) endSelecting();
    state.mode = "timeline";
    state.key = key;
    state.query = "";
    state.offset = 0;
    $("q").value = "";
    setStatus("Loading...");
    try {
      const res = await api(`/api/timeline/files?key=${encodeURIComponent(key)}&${listParams(0)}`);
      const data = await res.json();
      renderCrumb();
      renderFolders([]);
      $("files-title").textContent = `${data.title}: ${data.total} file(s)`;
      state.hasMore = data.has_more;
      state.offset = data.files.length;
      renderFiles(data.files, true);
      setStatus(data.files.length ? "" : "Nothing stored in this period.");
    } catch (e) { showError(e); }
  }

  async function openStorage() {
    const path = state.mode === "folder" ? state.path : "Root";
    try {
      const res = await api(`/api/storage?path=${encodeURIComponent(path)}`);
      const data = await res.json();
      const total = data.size || 1;
      const types = data.types.map((t) => h("div", { className: "listrow" },
        h("div", { className: "label", text: t.type }),
        h("div", { className: "info", text: `${fmtSize(t.size)} (${Math.round((t.size * 100) / total)}%)` })));
      const folders = data.folders.map((f) => h("div", { className: "listrow" },
        h("div", { className: "label", text: `📁 ${f.name} · ${f.count} file(s)` }),
        h("div", { className: "info", text: fmtSize(f.size) }),
        h("button", { text: "Open", on: { click: () => { closeSheet(); loadFolder(f.path); } } })));
      openSheet(`Storage: ${data.path.split("/").join(" › ")}`, [
        h("div", { className: "info", text: `${data.count} file(s), ${fmtSize(data.size) || "0 B"}` }),
        h("h3", { text: "By type" }), ...types,
        h("h3", { text: "By folder" }), ...folders,
      ]);
    } catch (e) { showError(e); }
  }

  // ---- share links ----
  async function openShares() {
    try {
      const res = await api("/api/shares");
      const data = await res.json();
      const rows = [];
      data.files.forEach((f) => rows.push(h("div", { className: "listrow" },
        h("div", { className: "label", text: `File: ${f.name}` }),
        h("button", { text: "Revoke", on: { click: () => revokeShare({ kind: "file", id: f.id }) } }))));
      data.folders.forEach((f) => rows.push(h("div", { className: "listrow" },
        h("div", { className: "label", text: `Folder: ${f.path.split("/").join(" › ")}` }),
        h("button", { text: "Revoke", on: { click: () => revokeShare({ kind: "folder", path: f.path }) } }))));
      if (!rows.length) rows.push(h("div", { className: "info", text: "No active links." }));
      openSheet("Share links", rows);
    } catch (e) { showError(e); }
  }

  async function revokeShare(payload) {
    try {
      await postJson("/api/shares/revoke", payload);
      openShares();
    } catch (e) { showError(e); }
  }

  // ---- wiring ----
  $("up").addEventListener("click", () => {
    if (state.mode === "folder" && state.path !== "Root") loadFolder(parentOf(state.path));
  });
  $("sort").addEventListener("change", () => { state.sort = $("sort").value; reload(); });
  $("q").addEventListener("input", () => {
    clearTimeout(searchTimer);
    const q = $("q").value.trim();
    searchTimer = setTimeout(() => (q ? runSearch(q) : loadFolder(state.path)), 300);
  });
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
  $("picker-close").addEventListener("click", () => { $("picker").hidden = true; });
  $("folder-btn").addEventListener("click", openFolderPanel);
  $("trash-view-btn").addEventListener("click", openTrash);
  $("shares-btn").addEventListener("click", openShares);
  $("timeline-btn").addEventListener("click", openTimeline);
  $("storage-btn").addEventListener("click", openStorage);

  updateBar();
  if (!initData) setStatus("Open this from your bot in Telegram.");
  else loadFolder("Root");
})();
