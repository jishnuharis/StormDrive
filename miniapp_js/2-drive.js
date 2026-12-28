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
    if (state.selecting) card.setAttribute("aria-pressed", String(state.picked.has(f.id)));
    const thumb = h("div", { className: "thumb", "data-type": f.type }, icon(f.type, 24), durationBadge(f.duration));
    Object.assign(card.dataset, { size: f.size || "", at: Date.parse(f.stored_at) || "" });
    const tick = h("span", { className: "tick", text: "✓" });
    if (f.favourite) {
      card.dataset.fav = "1";
      thumb.append(h("span", { className: "badge", title: "Favourite" }, icon("star", 12)));
    }
    const tag = f.tags && f.tags.length ? "#" + f.tags[0] : "";
    const dot = f.name.lastIndexOf("."), cut = dot > 0 ? dot : f.name.length;
    card.append(thumb, tick, h("div", { className: "meta" }, f.name.slice(0, cut), h("span", { className: "ext", text: f.name.slice(cut) })),
      h("div", { className: "meta sub" }, h("span", { className: "size", text: fmtSize(f.size) || "" }), tag ? "  " + tag : ""));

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
      mediaList = mediaListOf(card.parentNode.parentNode);
      audioIds = [...card.parentNode.parentNode.querySelectorAll(".file[data-audio]")].map((c) => Number(c.dataset.id));
      openFilePanel(f.id);
    });
    if (["audio", "music", "voice"].includes(f.type)) card.dataset.audio = "1";
    if (f.type === "photo" || f.type === "image") card.dataset.photo = "1";
    const kind = mediaKind(f);
    if (kind) card.dataset.media = kind;
    if (pref("thumbs") !== "off") loadThumb(f.id, thumb);
    return card;
  }

  function togglePick(id) {
    if (state.picked.has(id)) state.picked.delete(id); else state.picked.add(id);
    queueMicrotask(updateBar);
    buzz();
  }

  function showThumb(holder, url) {
    const badge = holder.querySelector(".dur");  // keep the overlay when the picture arrives
    holder.replaceChildren(h("img", { src: url, alt: "" }), ...(badge ? [badge] : []));
  }
  async function loadThumb(id, holder) {
    if (thumbCache.has(id)) return showThumb(holder, thumbCache.get(id));
    try {
      const res = await api(`/api/thumb/${id}?v=2`);
      const blob = await res.blob();
      if (!thumbCache.has(id)) thumbCache.set(id, URL.createObjectURL(blob));
      showThumb(holder, thumbCache.get(id));
      if (thumbCache.size > 600) {  // bound the memory: drop the oldest
        const [old, url] = thumbCache.entries().next().value;
        URL.revokeObjectURL(url);
        thumbCache.delete(old);
      }
    } catch (e) { /* keep the type label */ }
  }

  function listParams(offset) {
    return `sort=${state.sort}&type=${state.filter}&offset=${offset}`;
  }

  let listSeq = 0;      // newest list request wins
  let loadingMore = 0;

  let shownFolder = null;  // "path|sort and filter" of the folder listing on screen
  const skeletons = (n, cls = "") => Array.from({ length: n }, () => h("div", { className: ("skeleton " + cls).trim() }));
  async function loadFolder(path) {
    const seq = ++listSeq;
    const key = `${path}|${listParams(0)}`;
    const inPlace = state.mode === "folder" && shownFolder === key;  // a reload of what is on screen
    const moved = state.path !== path;
    if (moved || state.mode !== "folder") endSelecting();
    clearFolders();
    state.mode = "folder";
    state.path = path;
    state.query = "";
    state.offset = 0;
    $("q").value = "";
    const paint = (data) => {
      shownFolder = key;
      renderCrumb();
      renderFolders(data.folders);
      $("files-title").textContent = `${data.total} file(s)`;
      state.hasMore = data.has_more;
      state.offset = data.files.length;
      renderFiles(data.files, true);
      setStatus(data.folders.length || data.files.length ? "" : "Nothing here yet.");
    };
    // Show the saved copy, or a skeleton, straight away. The fresh listing follows.
    const saved = inPlace ? null : folderCache.get(key);
    if (saved) paint(saved.data);
    else if (!inPlace) {
      shownFolder = null;
      renderCrumb();
      state.hasMore = false;
      $("more").hidden = true;
      $("files-title").textContent = "";
      $("folders-wrap").hidden = $("files-wrap").hidden = false;
      $("folders").replaceChildren(...skeletons(2, "sk-tile"));
      $("files").replaceChildren(...skeletons(5, "sk-row"));
      setStatus("");
    }
    // A different folder starts at its top. If Files is not on screen, forget its old height.
    if (moved) { if (state.tab === "files") window.scrollTo({ top: 0, behavior: "instant" }); else scrollAt.delete("files"); }
    try {
      const res = await api(`/api/folder?path=${encodeURIComponent(path)}&${listParams(0)}`);
      const data = await res.json();
      if (seq !== listSeq) return;
      const json = JSON.stringify(data);
      if (!saved || saved.json !== json) paint(data);
      folderCache.set(key, { data, json });
    } catch (e) {
      if (seq !== listSeq) return;
      if (!saved && !inPlace) {
        $("folders").replaceChildren();
        $("files").replaceChildren();
        $("folders-wrap").hidden = $("files-wrap").hidden = true;
      }
      setStatus("");
      toast(e.message || "Could not load.", "Try again", reload);
    }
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
      if (pickedFolders.size || state.selecting) toggleFolder(f.path, tile); else loadFolder(f.path);
    }, { color: f.color, icon: f.icon, pinned: f.pinned });
    tile.dataset.path = f.path;
    tile.dataset.color = f.color || "";
    tile.dataset.icon = f.icon || "";
    tile.dataset.pinned = f.pinned ? "1" : "";
    tile.addEventListener("pointerdown", () => {
      held = false;
      timer = setTimeout(() => { held = true; buzz(); toggleFolder(f.path, tile); }, LONG_PRESS_MS);
    });
    ["pointerup", "pointerleave", "pointercancel"].forEach((ev) => tile.addEventListener(ev, () => clearTimeout(timer)));
    tile.addEventListener("contextmenu", (e) => e.preventDefault());
    return tile;
  }
  function toggleFolder(path, tile) {
    if (pickedFolders.has(path)) pickedFolders.delete(path); else pickedFolders.add(path);
    tile.classList.toggle("picked", pickedFolders.has(path));
    tile.setAttribute("aria-pressed", String(pickedFolders.has(path)));
    $("folder-bar").hidden = !pickedFolders.size;
    $("folder-picked").textContent = `${pickedFolders.size} folder(s)`;
  }
  function clearFolders() {
    pickedFolders.clear();
    document.querySelectorAll(".folder[aria-pressed]").forEach((t) => { t.classList.remove("picked"); t.removeAttribute("aria-pressed"); });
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

