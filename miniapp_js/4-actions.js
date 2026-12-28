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
    const newInput = h("input", { placeholder: "New folder name", maxlength: "200", "aria-label": "New folder name" });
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
      const renameInput = h("input", { value: path.split("/").pop(), maxlength: "200", "aria-label": "Folder name" });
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
      setStatus(left ? `${left} file(s) could not be deleted from Telegram and stayed in Trash.` : "Deleted for good.");
    } catch (e) { showError(e); }
    openTrash();
    reload();
  }

  // The server sends Trash in pages. Fetch pages until at least `wanted` files are loaded.
  async function loadTrash(wanted) {
    const data = { files: [], total: 0, has_more: false };
    do {
      const page = await (await api(`/api/trash?offset=${data.files.length}`)).json();
      data.files.push(...page.files);
      Object.assign(data, { total: page.total, has_more: page.has_more });
    } while (data.has_more && data.files.length < wanted);
    return data;
  }

  async function openTrash(wanted = 1) {
    try {
      const data = await loadTrash(wanted);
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
      if (data.files.length) rows.push(h("button", { className: "danger", text: "Empty Trash", on: { click: async () => {
        try { deleteForever((await loadTrash(Infinity)).files); } catch (e) { showError(e); }
      } } }));
      if (data.has_more) rows.push(button("Load more", () => openTrash(data.files.length + 1)));
      rows.forEach((row) => { if (row.classList?.contains("listrow")) row.querySelectorAll("button").forEach((b) => {
        const label = b.textContent;
        b.setAttribute("aria-label", label);
        b.classList.add("icon-action");
        b.replaceChildren(icon(label === "Restore" ? "restore" : "trash", 20));
      }); });
      openScreen("Trash", [h("p", { className: "info", text: "Deleted files are kept here for 30 days." }), ...rows]);
    } catch (e) { showError(e); }
  }

