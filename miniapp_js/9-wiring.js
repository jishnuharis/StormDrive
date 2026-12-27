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
