  // ---- offline favourites: copies kept on this device ----
  // Only what the app can show by itself is offered. Each copy is tied to the Telegram account that saved it.
  const OFFLINE_FILE_MAX = 500 * 1000 * 1000;   // the server refuses more than this too
  // What is left for offline files: most of the free space, or 1 GB where the browser will not say.
  async function offlineRoom(used) {
    const est = await navigator.storage?.estimate?.().catch(() => null);
    return est?.quota ? (est.quota - (est.usage || 0)) * 0.8 : 1000 * 1000 * 1000 - used;
  }
  const offlineUrls = new Map();                // id -> object URL of a copy that was opened
  const offlineOwner = () => window.Telegram.WebApp.initDataUnsafe?.user?.id || 0;
  const offlineKind = (f) => mediaKind(f) || (/\.(txt|md|csv|json|log|py|js|html|css)$/i.test(f.name) ? "text" : "");

  let offlineDbPromise = null;
  function offlineDb() {
    offlineDbPromise ||= new Promise((resolve, reject) => {
      const open = window.indexedDB.open("stormdrive-offline", 1);
      open.onupgradeneeded = () => open.result.createObjectStore("files", { keyPath: "id" });
      open.onsuccess = () => resolve(open.result);
      open.onerror = () => { offlineDbPromise = null; reject(open.error); };
    });
    return offlineDbPromise;
  }
  async function offlineTx(mode, run) {
    const db = await offlineDb();
    return new Promise((resolve, reject) => {
      const tx = db.transaction("files", mode);
      const request = run(tx.objectStore("files"));
      tx.oncomplete = () => resolve(request.result);
      tx.onerror = tx.onabort = () => reject(tx.error || new Error("This device could not store the file."));
    });
  }
  async function offlineAll() {
    try {
      return (await offlineTx("readonly", (s) => s.getAll())).filter((e) => e.owner === offlineOwner()).sort((a, b) => b.at - a.at);
    } catch (e) { return []; }  // no storage here: there is nothing kept
  }
  const offlineGet = async (id) => (await offlineAll()).find((e) => e.id === id) || null;

  // The service worker keeps the app itself, so it can reopen without a connection where the browser allows it.
  function offlineWorker(on) {
    const sw = navigator.serviceWorker;
    if (!sw) return;
    if (on) sw.register("/sw.js").catch(() => { /* the copies still work while the app is open */ });
    else {
      sw.getRegistrations().then((all) => all.forEach((r) => r.unregister())).catch(() => {});
      window.caches?.delete("stormdrive-shell-v1").catch(() => {});
    }
  }

  async function offlineSave(f) {
    if (!f.size || f.size > OFFLINE_FILE_MAX) throw new Error("Only files up to 500 MB can be kept offline.");
    const used = (await offlineAll()).reduce((n, e) => n + e.size, 0);
    if (f.size > await offlineRoom(used)) throw new Error("Not enough space on this device. Remove an offline file first.");
    if (!f.favourite) await postJson("/api/favourite", { id: f.id, on: true });
    setStatus("Saving for offline use...");
    const blob = await (await api(`/api/offline/${f.id}`)).blob();
    await offlineTx("readwrite", (s) => s.put({ id: f.id, owner: offlineOwner(), name: f.name, kind: offlineKind(f),
      size: blob.size, at: Date.now(), blob }));
    navigator.storage?.persist?.().catch(() => {});  // ask the browser not to clear it when space runs low
    offlineWorker(true);
  }

  async function offlineRemove(id) {
    await offlineTx("readwrite", (s) => s.delete(id));
    URL.revokeObjectURL(offlineUrls.get(id));
    offlineUrls.delete(id);
    if (!(await offlineAll()).length) offlineWorker(false);
  }
  async function offlineClear() {
    if (asks() && !(await confirmBox("Remove every offline copy from this device? The files stay in your drive."))) return;
    try {
      await offlineTx("readwrite", (s) => s.clear());
      offlineUrls.forEach((url) => URL.revokeObjectURL(url));
      offlineUrls.clear();
      offlineWorker(false);
      setStatus("Offline files removed.");
    } catch (e) { showError(e); }
  }

  // Copies follow the favourites: a file that was unfavourited or moved to Trash loses its copy.
  // Only a successful reply from the server removes anything, so being offline never does.
  async function offlineSync() {
    const kept = await offlineAll();  // read first: anything saved after this is left alone
    if (!kept.length) return false;
    const { files } = await (await api("/api/saved")).json();
    const live = new Map(files.map((f) => [f.id, f]));
    let changed = false;
    for (const entry of kept) {
      const f = live.get(entry.id);
      if (!f) await offlineRemove(entry.id);
      else if (f.name !== entry.name) await offlineTx("readwrite", (s) => s.put({ ...entry, name: f.name }));
      else continue;
      changed = true;
    }
    return changed;
  }
  let offlineTimer = 0;
  function offlineSyncSoon() {
    clearTimeout(offlineTimer);
    offlineTimer = setTimeout(() => offlineSync().then((changed) => {
      if (changed && state.tab === "saved" && savedView === "offline") showTab("saved");
    }).catch(() => { /* no connection: checked again next time */ }), 500);
  }

  // "Keep offline" for a selection: one at a time, and whatever cannot be kept is skipped.
  async function offlineKeepMany(ids) {
    let saved = 0, skipped = 0, why = "";
    for (const id of ids) {
      try {
        const f = await (await api(`/api/file/${id}`)).json();
        if (!offlineKind(f) || !window.indexedDB) { skipped++; why ||= "This type cannot be opened offline."; continue; }
        if (!(await offlineGet(id))) await offlineSave(f);
        saved++;
      } catch (e) { skipped++; why ||= e.message; }
    }
    setStatus(`Kept ${saved} offline.` + (skipped ? ` Skipped ${skipped}: ${why}` : ""));
    reload();
  }

  // The button in the file panel. Null for types the app cannot show without a connection.
  function offlineTile(f, favourited) {
    if (!offlineKind(f) || !window.indexedDB) return null;
    const text = h("span", { text: "Keep offline" });
    const btn = h("button", { className: "tile" }, icon("cloud", 22), text);
    let kept = false;
    const paint = () => { text.textContent = kept ? "Remove offline" : "Keep offline"; btn.setAttribute("aria-pressed", String(kept)); };
    const refresh = () => offlineGet(f.id).then((e) => { kept = !!e; paint(); });
    btn.refresh = refresh;
    refresh();
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        if (kept) { await offlineRemove(f.id); kept = false; setStatus("Offline copy removed."); }
        else {
          await offlineSave(f);
          kept = true;
          f.favourite = true;
          favourited();
          setStatus("Saved offline. Find it in Saved, under Offline.");
        }
        paint();
        reload();
      } catch (e) { showError(e); }
      btn.disabled = false;
    });
    return btn;
  }

  // The list under Saved > Offline.
  function offlineRows(list) {
    if (!list.length) return [emptyState("No offline files", "Open a photo, video, song, PDF or text file and tap Keep offline. A copy is removed when its file stops being a favourite.")];
    return [h("div", { className: "info", text: `${list.length} file(s) on this device · ${fmtSize(list.reduce((n, e) => n + e.size, 0))}` }),
      ...list.map((e) => h("div", { className: "listrow" },
        h("div", { className: "label" }, h("div", { className: "one", text: e.name }),
          h("small", { className: "one hint", text: fmtSize(e.size) })),
        h("button", { text: "Open", "aria-label": `Open ${e.name}`, on: { click: () => openOffline(e.id) } }),
        h("button", { text: "Remove", "aria-label": `Remove ${e.name}`, on: { click: async () => {
          try { await offlineRemove(e.id); showTab("saved"); } catch (err) { showError(err); }
        } } })))];
  }

  async function openOffline(id) {
    try {
      const entry = await offlineGet(id);
      if (!entry) throw new Error("That offline copy is no longer on this device.");
      if (entry.kind === "pdf") return await showPdf(id, entry.name, entry.blob);
      let node;
      if (entry.kind === "text") {
        node = h("pre", { className: "offline-text", text: (await entry.blob.text()).slice(0, 200000) });
      } else {
        // The URL is only ever a picture or media source, never opened as a page.
        if (!offlineUrls.has(id)) offlineUrls.set(id, URL.createObjectURL(entry.blob));
        const src = offlineUrls.get(id);
        if (entry.kind === "photo") node = h("div", { className: "stage screen-stage" }, h("img", { className: "preview", src, alt: entry.name }));
        else {
          node = h(entry.kind, { className: "preview", controls: "", playsinline: "", src });
          node.dataset.name = entry.name;
          closeMini();
        }
      }
      openScreen(entry.name, [node]);
    } catch (e) { showError(e); }
  }
