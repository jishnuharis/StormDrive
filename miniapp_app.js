// StormDrive Mini App. Plain script: no inline code, so the page's Content-Security-Policy stays strict.
(function () {
  "use strict";

  const tg = window.Telegram && window.Telegram.WebApp;
  if (tg) { tg.ready(); tg.expand(); }
  const initData = tg ? tg.initData : "";
  const SESSION_MSG = "This drive opens only for its owner, from the bot in Telegram. If it has been open for an hour, reopen it from the bot.";

  let current = "Root";
  let selecting = false;
  let picked = new Set();   // file IDs selected in select mode
  let thumbUrls = [];       // object URLs to release on the next render
  let searchTimer = null;

  const $ = (id) => document.getElementById(id);

  async function api(url, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    opts.headers = Object.assign({ "X-Init-Data": initData }, opts.headers);
    const res = await fetch(url, opts);
    if (res.status === 401) throw new Error(SESSION_MSG);
    if (!res.ok) {
      let message = "Request failed.";
      try { message = (await res.json()).error || message; } catch (e) { /* not JSON */ }
      throw new Error(message);
    }
    return res;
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
    $("bar").hidden = !selecting;
    $("picked").textContent = picked.size + " selected";
    $("select-toggle").classList.toggle("on", selecting);
    $("select-toggle").textContent = selecting ? "Done" : "Select";
    $("move-btn").disabled = picked.size === 0;
    $("trash-btn").disabled = picked.size === 0;
  }

  function endSelecting() {
    selecting = false;
    picked = new Set();
    updateBar();
  }

  // Update the selection marks on the cards already on screen.
  function refreshCards() {
    document.querySelectorAll("#files .file").forEach((card) => {
      card.classList.toggle("picked", picked.has(Number(card.dataset.id)));
    });
    updateBar();
  }

  async function loadFolder(path) {
    if (current !== path) endSelecting();
    current = path;
    $("q").value = "";
    $("crumb").textContent = path.split("/").join(" › ");
    setStatus("Loading...");
    try {
      const sort = $("sort").value;
      const res = await api(`/api/folder?path=${encodeURIComponent(path)}&sort=${sort}`);
      const data = await res.json();
      render(data.folders, data.files, `${data.files.length} file(s) here`);
    } catch (e) { showError(e); }
  }

  async function runSearch(q) {
    setStatus("Searching...");
    try {
      const res = await api(`/api/search?q=${encodeURIComponent(q)}`);
      const data = await res.json();
      $("crumb").textContent = `Search: ${q}`;
      render([], data.files, `${data.files.length} match(es)`);
    } catch (e) { showError(e); }
  }

  function render(folders, list, title) {
    releaseThumbs();
    const fl = $("folders");
    fl.innerHTML = "";
    folders.forEach((f) => {
      const b = document.createElement("button");
      b.className = "folder";
      b.textContent = `📁 ${f.name} (${f.count})`;
      b.addEventListener("click", () => loadFolder(f.path));
      fl.appendChild(b);
    });
    $("folders-wrap").hidden = folders.length === 0;

    const grid = $("files");
    grid.innerHTML = "";
    $("files-title").textContent = title;
    list.forEach((f) => grid.appendChild(fileCard(f)));
    $("files-wrap").hidden = list.length === 0;
    setStatus(folders.length || list.length ? "" : "Nothing here yet.");
    updateBar();
  }

  function fileCard(f) {
    const card = document.createElement("button");
    card.className = "file" + (picked.has(f.id) ? " picked" : "");
    card.dataset.id = f.id;

    const thumb = document.createElement("div");
    thumb.className = "thumb";
    thumb.textContent = f.type;
    card.appendChild(thumb);

    const tick = document.createElement("span");
    tick.className = "tick";
    tick.textContent = "✓";
    card.appendChild(tick);

    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = f.name;
    const sub = document.createElement("div");
    sub.className = "meta sub";
    sub.textContent = fmtSize(f.size);
    card.appendChild(meta);
    card.appendChild(sub);

    card.addEventListener("click", () => (selecting ? togglePick(f.id, card) : openFile(f.id)));
    loadThumb(f.id, thumb);
    return card;
  }

  function togglePick(id, card) {
    if (picked.has(id)) picked.delete(id); else picked.add(id);
    card.classList.toggle("picked", picked.has(id));
    updateBar();
  }

  async function loadThumb(id, holder) {
    try {
      const res = await api(`/api/thumb/${id}`);
      const url = URL.createObjectURL(await res.blob());
      thumbUrls.push(url);
      const img = document.createElement("img");
      img.src = url;
      img.alt = "";
      holder.textContent = "";
      holder.appendChild(img);
    } catch (e) { /* keep the type label */ }
  }

  async function openFile(id) {
    try {
      const res = await api(`/api/open/${id}`);
      const data = await res.json();
      if (tg && tg.openTelegramLink) tg.openTelegramLink(data.url);
      else window.open(data.url, "_blank", "noopener");
    } catch (e) { showError(e); }
  }

  function confirmTrash(count) {
    const text = `Move ${count} file(s) to Trash? They stay there for 30 days.`;
    if (tg && tg.showConfirm) {
      return new Promise((resolve) => tg.showConfirm(text, (ok) => resolve(ok)));
    }
    return Promise.resolve(window.confirm(text));
  }

  async function trashPicked() {
    const ids = Array.from(picked);
    if (!ids.length) return;
    if (!(await confirmTrash(ids.length))) return;
    try {
      const res = await api("/api/trash", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids }),
      });
      const data = await res.json();
      endSelecting();
      setStatus(`Moved ${data.trashed} file(s) to Trash.`);
      await loadFolder(current);
    } catch (e) { showError(e); }
  }

  async function openPicker() {
    if (!picked.size) return;
    try {
      const res = await api("/api/folders");
      const data = await res.json();
      const list = $("picker-list");
      list.innerHTML = "";
      data.folders.forEach((path) => {
        const b = document.createElement("button");
        b.textContent = path.split("/").join(" › ");
        b.addEventListener("click", () => moveTo(path));
        list.appendChild(b);
      });
      $("picker").hidden = false;
    } catch (e) { showError(e); }
  }

  async function moveTo(dest) {
    const ids = Array.from(picked);
    try {
      const res = await api("/api/move", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ids, dest }),
      });
      const data = await res.json();
      $("picker").hidden = true;
      endSelecting();
      setStatus(`Moved ${data.moved} file(s).`);
      await loadFolder(current);
    } catch (e) { $("picker").hidden = true; showError(e); }
  }

  $("up").addEventListener("click", () => {
    if (current !== "Root") loadFolder(current.split("/").slice(0, -1).join("/") || "Root");
  });
  $("sort").addEventListener("change", () => { if (!$("q").value) loadFolder(current); });
  $("q").addEventListener("input", () => {
    clearTimeout(searchTimer);
    const q = $("q").value.trim();
    searchTimer = setTimeout(() => (q ? runSearch(q) : loadFolder(current)), 300);
  });
  $("select-toggle").addEventListener("click", () => {
    if (selecting) endSelecting(); else { selecting = true; picked = new Set(); }
    refreshCards();
  });
  $("cancel-btn").addEventListener("click", () => { endSelecting(); refreshCards(); });
  $("move-btn").addEventListener("click", openPicker);
  $("trash-btn").addEventListener("click", trashPicked);
  $("picker-close").addEventListener("click", () => { $("picker").hidden = true; });

  updateBar();
  if (!initData) setStatus("Open this from your bot in Telegram.");
  else loadFolder("Root");
})();
