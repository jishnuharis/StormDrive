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
  // Tab stays inside an open sheet or picker.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Tab") return;
    const box = !$("picker").hidden ? $("picker").firstElementChild : !$("sheet").hidden ? $("sheet-box") : null;
    if (!box) return;
    const stops = [...box.querySelectorAll("button, input, select, textarea, summary, a[href], [tabindex='0']")]
      .filter((el) => !el.disabled && el.getClientRects().length);
    if (!stops.length) return;
    const first = stops[0], last = stops[stops.length - 1];
    const inside = box.contains(document.activeElement) && document.activeElement !== box;
    if (e.shiftKey && (!inside || document.activeElement === first)) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && (!inside || document.activeElement === last)) { e.preventDefault(); first.focus(); }
  });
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
  const label = (id, glyph, text) => $(id).replaceChildren(icon(glyph, 20), h("span", { text }));
  [["share-btn", "share", "Share"], ["move-btn", "folder", "Move"], ["copy-btn", "copy", "Copy"], ["rename-btn", "edit", "Rename"],
    ["all-btn", "checkall", "Select all"], ["none-btn", "uncheck", "Deselect all"], ["invert-btn", "invert", "Invert selection"],
    ["trash-btn", "trash", "Move to Trash"], ["offline-btn", "cloud", "Keep offline"], ["folder-share", "share", "Share"], ["folder-all", "checkall", "Select all"],
    ["folder-none", "uncheck", "Deselect all"], ["folder-invert", "invert", "Invert selection"],
    ["folder-trash", "trash", "Move to Trash"]].forEach((row) => label(...row));
  // The labels follow what is selected: pin or unpin, add or remove.
  const menuLabels = () => {
    const tiles = [...document.querySelectorAll("#folders .folder.picked")];
    const pinned = tiles.length > 0 && tiles.every((t) => t.dataset.pinned);
    label("folder-pin", pinned ? "unpin" : "pin", pinned ? "Unpin" : "Pin");
    const picked = [...document.querySelectorAll(".file.picked")];
    const fav = picked.length > 0 && picked.every((c) => c.dataset.fav);
    label("fav-btn", "star", fav ? "Remove from favourites" : "Add to favourites");
    $("share-btn").disabled = $("rename-btn").disabled = state.picked.size !== 1;
    $("folder-share").disabled = pickedFolders.size !== 1;
  };
  ["bar-more", "folder-more"].forEach((id) => $(id).addEventListener("click", () => {
    const menu = $(id).parentNode.querySelector(".menu");
    menuLabels();
    menu.hidden = !menu.hidden;
    $(id).setAttribute("aria-expanded", String(!menu.hidden));
  }));
  document.querySelectorAll("#bar .menu, #folder-bar .menu").forEach((menu) => menu.addEventListener("click", () => { menu.hidden = true; }));
  $("share-btn").addEventListener("click", () => openShareSheet({ id: [...state.picked][0] }));
  $("folder-share").addEventListener("click", () => openShareSheet({ path: [...pickedFolders][0] }));
  $("none-btn").addEventListener("click", () => { state.picked = new Set(); refreshCards(); updateBar(); });
  $("invert-btn").addEventListener("click", () => {
    document.querySelectorAll(`${state.tab === "files" ? "#files" : "#view"} .file:not([hidden])`).forEach((c) => {
      const id = Number(c.dataset.id);
      if (!state.picked.delete(id)) state.picked.add(id);
    });
    refreshCards(); updateBar();
  });
  const pickFolders = (want) => document.querySelectorAll("#folders .folder").forEach((t) => {
    if (want(pickedFolders.has(t.dataset.path)) !== pickedFolders.has(t.dataset.path)) toggleFolder(t.dataset.path, t);
  });
  $("folder-all").addEventListener("click", () => pickFolders(() => true));
  $("folder-none").addEventListener("click", clearFolders);
  $("folder-invert").addEventListener("click", () => pickFolders((on) => !on));
  // Pin only what is not pinned yet, or unpin when all of them are.
  $("folder-pin").addEventListener("click", async () => {
    const tiles = [...document.querySelectorAll("#folders .folder.picked")];
    const unpin = tiles.every((t) => t.dataset.pinned);
    try {
      for (const t of tiles) if (unpin || !t.dataset.pinned) await postJson("/api/pin", { path: t.dataset.path });
      setStatus(unpin ? "Unpinned." : "Pinned.");
    } catch (e) { showError(e); }
    clearFolders();
    reload();
  });
  $("folder-trash").addEventListener("click", () => actOnFolders("/api/folder/trash", "Move these folders and everything in them to Trash?"));
  $("folder-cancel").addEventListener("click", clearFolders);
  $("tabs").addEventListener("click", clearFolders);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") clearFolders(); });
  Object.assign(ICONS, {
    play: "M8 5l11 7-11 7z", share: "M12 15V4m-4 4l4-4 4 4M5 13v7h14v-7",
    download: "M12 4v11m-4-4l4 4 4-4M5 20h14", star: "M12 4l2.4 5 5.6.7-4 3.8 1 5.5-5-2.7-5 2.7 1-5.5-4-3.8 5.6-.7z",
  });
  syncToolbar();
  setupMenu();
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
      document.querySelectorAll("#chips .chip").forEach((c) => {
        c.classList.toggle("on", c === chip);
        c.setAttribute("aria-pressed", String(c === chip));
      });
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
  $("zip-btn").addEventListener("click", () => {
    if (state.picked.size) downloadZip({ ids: Array.from(state.picked) });
  });
  $("offline-btn").addEventListener("click", () => {
    if (state.picked.size) offlineKeepMany(Array.from(state.picked));
  });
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
    const kept = await offlineAll();
    if (kept.length) offlineWorker(true);
    try {
      const me = await (await api("/api/me")).json();
      if (me.max_upload) maxUpload = me.max_upload;
      offlineSyncSoon();  // catch up with changes made in the chat or on another device
    }
    catch (e) {
      if (e.message === SESSION_MSG) return showGuest();
      // No connection: go straight to what is on the device. The other views offer a retry.
      if (kept.length && (e instanceof TypeError || !navigator.onLine)) { savedView = "offline"; return showTab("saved"); }
    }
    loadFolder("Root");
    showTab(pref("start") === "files" ? "files" : "home");
  }
  if (!initData) showGuest();
  else boot();
})();
