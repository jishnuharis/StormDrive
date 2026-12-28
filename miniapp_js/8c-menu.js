  // ---- the ⋮ menu, selection header and clipboard ----
  let clip = null;  // { mode: "cut" | "copy", files: [ids], folders: [paths] }
  const drop = h("div", { className: "drop menu", role: "menu", hidden: "" });
  const item = (glyph, text, run, cls = "") => h("button", { role: "menuitem", className: cls, on: { click: (e) => {
    e.stopPropagation(); drop.hidden = true; run(); } } }, icon(glyph, 20), h("span", { text }));
  const openDrop = (rows) => { drop.replaceChildren(...rows.filter(Boolean)); drop.hidden = false; };
  const done = () => { endSelecting(); clearFolders(); refreshCards(); };

  function take(mode) {
    clip = { mode, files: [...state.picked], folders: [...pickedFolders] };
    done();
    paintClip(true);
  }
  // The round button shows once after a cut or copy. Later pastes are in the menu.
  function paintClip(fresh) {
    $("paste-dock").hidden = !(clip && fresh);
    document.querySelectorAll("#files .file, #folders .folder").forEach((el) => el.classList.toggle("cut",
      clip?.mode === "cut" && (clip.files.includes(Number(el.dataset.id)) || clip.folders.includes(el.dataset.path))));
  }
  async function paste(dest = state.path) {
    if (!clip) return;
    const { mode, files, folders } = clip;
    $("paste-dock").hidden = true;
    try {
      for (const path of folders) await postJson(`/api/folder/${mode === "cut" ? "move" : "copy"}`, { path, dest });
      if (files.length && mode === "cut") await inBatches("/api/move", files, { dest });
      else if (files.length) await inBatches("/api/bulk", files, { action: "copy", dest });
      setStatus("Pasted.");
      if (mode === "cut") clip = null;
    } catch (e) { showError(e); }
    done();
    reload();
  }

  async function moveFolders() {
    const paths = [...pickedFolders];
    try {
      const { folders } = await (await api("/api/folders")).json();
      const pick = h("select", { "aria-label": "Destination" }, ...[...new Set(["Root", ...folders])]
        .filter((f) => !paths.some((p) => f === p || f.startsWith(p + "/"))).map((f) => h("option", { value: f, text: f })));
      openSheet("Move to", [pick, h("button", { className: "primary", text: "Move here", on: { click: () => {
        clip = { mode: "cut", files: [...state.picked], folders: paths }; closeSheet(); paste(pick.value); } } })]);
    } catch (e) { showError(e); }
  }
  function renameFolder(path) {
    const input = h("input", { value: path.split("/").pop(), maxlength: "200", "aria-label": "Folder name" });
    openSheet("Rename folder", [input, h("button", { className: "primary", text: "Save", on: { click: async () => {
      try { await postJson("/api/folder/rename", { path, name: input.value }); closeSheet(); done(); reload(); } catch (e) { showError(e); }
    } } })]);
  }
  function styleFolder(path, kind) {
    const tile = document.querySelector(`#folders .folder[data-path="${CSS.escape(path)}"]`);
    const now = { color: tile.dataset.color || "blue", icon: tile.dataset.icon || "folder" };
    const choices = (kind === "color" ? FOLDER_COLORS : FOLDER_ICONS).map((v) => h("button", {
      className: kind === "color" ? "dot tone-" + v : "pick", "aria-label": v, "aria-pressed": String(v === now[kind]),
      on: { click: async () => {
        try { await postJson("/api/folder/style", { path, ...now, [kind]: v }); closeSheet(); done(); reload(); } catch (e) { showError(e); }
      } } }, kind === "icon" ? icon(v, 22) : ""));
    openSheet(kind === "color" ? "Folder colour" : "Folder icon",
      [h("div", { className: `picks ${kind === "color" ? "colors" : "icons"}` }, ...choices)]);
  }

  // A second page of the same box, with a way back to the first.
  const subMenu = (title, back, rows) => openDrop([item("back", title, back, "drop-title"), ...rows]);

  function newFolder() {
    const parent = state.mode === "folder" ? state.path : "Root";
    const style = { color: "blue", icon: "folder" };
    const input = h("input", { placeholder: "Folder name", maxlength: "200", "aria-label": "Folder name", autocomplete: "off" });
    const tile = h("div", { className: "tile" });
    const title = h("b", { text: "Untitled folder" });
    const where = h("small", { text: "In " + (parent === "Root" ? "My Drive" : parent.split("/").pop()) });
    const colors = h("div", { className: "picks colors" }), icons = h("div", { className: "picks icons" });
    const create = h("button", { className: "primary", text: "Create folder" });
    const paint = () => {
      const name = input.value.trim();
      tile.className = "tile tone-" + style.color;
      tile.replaceChildren(icon(style.icon, 26));
      title.textContent = name || "Untitled folder";
      create.disabled = !name;
      colors.replaceChildren(...FOLDER_COLORS.map((c) => h("button", { className: "dot tone-" + c, "aria-label": c + " colour",
        "aria-pressed": String(c === style.color), on: { click: () => { style.color = c; paint(); } } })));
      icons.replaceChildren(...FOLDER_ICONS.map((n) => h("button", { className: "pick", "aria-label": n,
        "aria-pressed": String(n === style.icon), on: { click: () => { style.icon = n; paint(); } } }, icon(n, 22))));
    };
    const submit = async () => {
      if (!input.value.trim()) return;
      create.disabled = true;
      try {
        await postJson("/api/folder/create", { parent, name: input.value, ...style });
        closeSheet(); reload();
      } catch (e) { create.disabled = false; showError(e); }
    };
    input.addEventListener("input", paint);
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") submit(); });
    create.addEventListener("click", submit);
    paint();
    openSheet("New folder", [
      h("div", { className: "folder-preview" }, tile, h("div", { className: "folder-info" }, title, where)),
      h("label", { className: "folder-field" }, h("span", { text: "Name" }), input),
      h("div", { className: "folder-group" }, h("span", { text: "Colour" }), colors),
      h("div", { className: "folder-group" }, h("span", { text: "Icon" }), icons),
      create,
    ]);
  }

  function selectionMenu() {
    const files = [...state.picked], folders = [...pickedFolders], total = files.length + folders.length;
    const one = total === 1, onlyFiles = total && !folders.length, onlyFolders = total && !files.length;
    const tiles = [...document.querySelectorAll("#folders .folder.picked")];
    const pinned = tiles.every((t) => t.dataset.pinned);
    const fav = [...document.querySelectorAll(".file.picked")].every((c) => c.dataset.fav);
    openDrop([
      total && item("cut", "Cut", () => take("cut")),
      total && item("copy", "Copy", () => take("copy")),
      clip && one && onlyFolders && item("paste", "Paste into folder", () => paste(folders[0])),
      total && item("folder", "Move to…", () => (onlyFiles ? openPicker() : moveFolders())),
      one && item("sliders", "Properties", () => subMenu("Properties", selectionMenu, [
        item("edit", "Rename", () => (folders.length ? renameFolder(folders[0]) : $("rename-btn").click())),
        onlyFolders && item("folder", "Change icon", () => styleFolder(folders[0], "icon")),
        onlyFolders && item("chart", "Change colour", () => styleFolder(folders[0], "color")),
      ])),
      onlyFiles && item("star", fav ? "Remove from favourites" : "Add to favourites", () => $("fav-btn").click()),
      onlyFolders && item(pinned ? "unpin" : "pin", pinned ? "Unpin" : "Pin", () => $("folder-pin").click()),
      one && item("share", "Share", () => openShareSheet(files.length ? { id: files[0] } : { path: folders[0] })),
      one && onlyFiles && item("download", "Download", () => download(files[0])),
      one && item("info", "Details", () => (files.length ? openFilePanel(files[0]) : openStorage(folders[0]))),
      item("checkall", "Select all", () => { $("all-btn").click(); $("folder-all").click(); }),
      total && item("uncheck", "Deselect all", () => { $("none-btn").click(); clearFolders(); }),
      item("invert", "Invert selection", () => { $("invert-btn").click(); $("folder-invert").click(); }),
      total && item("trash", "Move to Trash", async () => {
        if (!folders.length) return trashPicked();
        if (!await confirmBox(`Move ${total} item(s) and everything in them to Trash?`)) return;
        try {
          for (const path of folders) await postJson("/api/folder/trash", { path });
          if (files.length) await inBatches("/api/bulk", files, { action: "trash" });
        } catch (e) { showError(e); }
        done(); reload();
      }, "danger"),
    ]);
  }

  const SORTS = [["newest", "Newest"], ["oldest", "Oldest"], ["alpha", "A to Z"], ["size", "Largest"]];
  const sortMenu = () => subMenu("Sort by", mainMenu, SORTS.map(([v, text]) =>
    item(state.sort === v ? "checkall" : "uncheck", text, () => { $("sort").value = v; $("sort").dispatchEvent(new Event("change")); })));

  function mainMenu() {
    const grid = document.documentElement.dataset.view === "grid";
    openDrop([
      item("checkall", "Select items", () => { state.selecting = true; updateBar(); refreshCards(); }),
      item("folder", "New folder", newFolder),
      item("upload", "Upload file", () => $("upload-input").click()),
      clip && item("paste", "Paste", () => paste()),
      item("sliders", "Sort by", sortMenu),
      item("files", grid ? "List view" : "Grid view", () => { pref("view", grid ? "list" : "grid"); applyPrefs(); }),
      item("gear", "Settings", () => showTab("more")),
      item("info", "About", openAbout),
      item("close", "Exit", () => window.Telegram.WebApp.close()),
    ]);
  }

  function setupMenu() {
    const paster = h("div", { id: "paste-dock", hidden: "" },
      h("button", { "aria-label": "Cancel paste", on: { click: () => { clip = null; paintClip(); } } }, icon("close", 14)),
      h("button", { className: "paste-fab", "aria-label": "Paste here", on: { click: () => paste() } }, icon("paste", 24)));
    const head = h("div", { id: "sel-head", hidden: "" },
      h("button", { "aria-label": "Clear selection", on: { click: done } }, icon("close", 20)), h("b", {}));
    $("up").parentNode.prepend(head);
    document.body.append(drop, paster);
    const sync = () => {
      const count = state.picked.size + pickedFolders.size;
      const on = state.selecting || count > 0;
      head.hidden = !on;
      head.lastChild.textContent = `${count} selected`;
      document.body.classList.toggle("selecting", on);
      window.Telegram?.WebApp?.MainButton?.hide();
    };
    new MutationObserver(sync).observe($("bar").parentNode, { subtree: true, attributes: true, childList: true });
    new MutationObserver(() => paintClip(!paster.hidden)).observe($("files"), { childList: true });
    new MutationObserver(() => paintClip(!paster.hidden)).observe($("folders"), { childList: true });
    $("tools-btn").addEventListener("click", (e) => {
      e.stopPropagation();
      if (!drop.hidden) { drop.hidden = true; return; }
      if (state.picked.size || pickedFolders.size || state.selecting) selectionMenu(); else mainMenu();
    });
    document.addEventListener("click", (e) => { if (!drop.contains(e.target)) drop.hidden = true; });
  }

