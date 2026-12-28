  // ---- desktop layout: folder sidebar, mouse selection and keyboard shortcuts ----
  const wide = window.matchMedia("(min-width: 900px) and (pointer: fine)");
  const tree = h("div", { className: "desk-tree" });
  const side = h("aside", { className: "desk-side", "aria-label": "Folders" },
    h("button", { className: "primary", text: "Upload  (U)", on: { click: () => $("upload-input").click() } }),
    tree, h("button", { text: "Shortcuts  (?)", on: { click: () => shortcutHelp() } }));
  document.body.append(side);

  let treeTimer = 0;
  function drawTree() {
    clearTimeout(treeTimer);
    treeTimer = setTimeout(async () => {
      if (!wide.matches || guest) return;
      try {
        const { folders } = await (await api("/api/folders")).json();
        tree.replaceChildren(...[...folders].sort().map((path) => {
          const row = h("button", { text: path === "Root" ? "My Drive" : path.split("/").pop(), title: path,
            className: path === state.path ? "on" : "", on: { click: () => openFolder(path) } });
          row.style.paddingLeft = `${0.5 + (path.split("/").length - 1) * 0.875}rem`;
          return row;
        }));
      } catch (e) { /* the sidebar is a shortcut; Files still works */ }
    }, 200);
  }
  new MutationObserver(drawTree).observe($("crumb"), { childList: true });
  function setDesktop() {
    document.documentElement.toggleAttribute("data-desktop", wide.matches);
    drawTree();
  }
  wide.addEventListener("change", setDesktop);
  setDesktop();

  // Telegram picks the window size, so on a computer ask for full screen. The choice is remembered.
  const app = window.Telegram.WebApp;
  const canFill = ["tdesktop", "macos"].includes(app.platform) && app.isVersionAtLeast?.("8.0");
  function toggleFullscreen() {
    if (!canFill) return;
    pref("fullscreen", app.isFullscreen ? "off" : "on");
    if (app.isFullscreen) app.exitFullscreen(); else app.requestFullscreen();
  }
  if (canFill) {
    side.append(h("button", { text: "Full screen  (F)", on: { click: toggleFullscreen } }));
    if (pref("fullscreen") !== "off" && !app.isFullscreen) app.requestFullscreen();
  }

  function shortcutHelp() {
    openSheet("Keyboard shortcuts", [["1 – 5", "Home, Files, Recent, Saved, Settings"], ["/", "Search"], ["U", "Upload"],
      ["N", "New folder"], ["V", "List or cards"], ["R", "Refresh"], ["F", "Full screen on or off"], ["Arrows", "Move between files"], ["Space", "Select file"],
      ["Ctrl or Shift + click", "Select several or a range"], ["Right-click", "Actions menu"], ["F2", "Rename"],
      ["Delete", "Move to Trash"], ["Backspace", "Up one folder"], ["Esc", "Close or deselect"]]
      .map(([keys, what]) => h("div", { className: "desk-key" }, h("kbd", { text: keys }), h("span", { text: what }))));
  }

  const fileCards = () => [...document.querySelectorAll("#files .file")].filter((c) => !c.hidden);
  function selectCards(ids) {
    state.selecting = true;
    state.picked = new Set(ids);
    refreshCards();
    updateBar();
  }
  let anchor = null;  // where a Shift + click range starts
  // Capture phase, so a modified click selects instead of opening the file.
  $("files").addEventListener("click", (e) => {
    const card = e.target.closest(".file");
    if (!wide.matches || !card || !(e.ctrlKey || e.metaKey || e.shiftKey)) return;
    e.preventDefault();
    e.stopPropagation();
    const id = Number(card.dataset.id), ids = fileCards().map((c) => Number(c.dataset.id));
    const picked = new Set(state.selecting ? state.picked : []);
    if (e.shiftKey && ids.includes(anchor)) {
      const [a, b] = [ids.indexOf(anchor), ids.indexOf(id)].sort((x, y) => x - y);
      ids.slice(a, b + 1).forEach((i) => picked.add(i));
    } else {
      if (picked.has(id)) picked.delete(id); else picked.add(id);
      anchor = id;
    }
    selectCards(picked);
  }, true);

  document.addEventListener("contextmenu", (e) => {
    const card = e.target.closest("#files .file"), tile = e.target.closest("#folders .folder");
    if (!wide.matches || !(card || tile)) return;
    e.preventDefault();
    const already = card ? state.picked.has(Number(card.dataset.id)) : pickedFolders.has(tile.dataset.path);
    if (!already) {
      endSelecting();
      clearFolders();
      refreshCards();
      if (card) selectCards([Number(card.dataset.id)]); else toggleFolder(tile.dataset.path, tile);
    }
    selectionMenu();
  });

  function moveFocus(key) {
    const cards = fileCards();
    if (!cards.length) return;
    const at = cards.indexOf(document.activeElement);
    const columns = cards.filter((c) => c.offsetTop === cards[0].offsetTop).length;
    const step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -columns, ArrowDown: columns }[key];
    cards[at < 0 ? 0 : Math.max(0, Math.min(cards.length - 1, at + step))].focus();
  }

  document.addEventListener("keydown", (e) => {
    if (!wide.matches || guest || e.ctrlKey || e.metaKey || e.altKey || overlays().length
        || e.target.closest("input, textarea, select, video, audio, .drop")) return;
    const inFiles = state.tab === "files";
    const focused = document.activeElement?.closest("#files .file");
    const needPick = () => { if (!state.picked.size && !pickedFolders.size && focused) selectCards([Number(focused.dataset.id)]); };
    const tab = ["home", "files", "recent", "saved", "more"][Number(e.key) - 1];
    const run = tab ? () => showTab(tab) : {
      "/": () => { showTab("files"); $("q").focus(); },
      "?": shortcutHelp,
      u: () => $("upload-input").click(),
      n: () => { showTab("files"); newFolder(); },
      r: reload,
      f: canFill && toggleFullscreen,
      v: () => {
        const next = document.documentElement.dataset.view === "list" ? "cards" : "list";
        pref("view", next);
        document.documentElement.dataset.view = next;
        settingsSync?.();
      },
      Backspace: inFiles && state.path !== "Root" && (() => loadFolder(parentOf(state.path))),
      F2: inFiles && (() => {
        needPick();
        if (pickedFolders.size === 1 && !state.picked.size) renameFolder([...pickedFolders][0]);
        else if (state.picked.size === 1) $("rename-btn").click();
      }),
      Delete: inFiles && (() => { needPick(); if (pickedFolders.size) selectionMenu(); else if (state.picked.size) trashPicked(); }),
      " ": inFiles && focused && (() => {
        const id = Number(focused.dataset.id), picked = new Set(state.picked);
        if (picked.has(id)) picked.delete(id); else picked.add(id);
        selectCards(picked);
      }),
      ArrowLeft: inFiles && (() => moveFocus(e.key)), ArrowRight: inFiles && (() => moveFocus(e.key)),
      ArrowUp: inFiles && focused && (() => moveFocus(e.key)), ArrowDown: inFiles && focused && (() => moveFocus(e.key)),
    }[e.key.length === 1 ? e.key.toLowerCase() : e.key];
    if (!run) return;
    e.preventDefault();
    run();
  });

