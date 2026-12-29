  // ---- upload and share ----
  // One queue for every upload. It lives as long as the Mini App stays open.
  let queue = [];
  let pumping = false;
  const queueBox = h("div", {});
  const queueChip = h("button", { id: "queue-chip", hidden: "", on: { click: () => openUploads() } });
  queueChip.hidden = true;
  document.body.appendChild(queueChip);

  const waiting = () => queue.filter((u) => u.state === "waiting" || u.state === "active");
  const retryable = (u) => (u.state === "failed" || u.state === "cancelled") && !u.tooBig;
  const pausable = (u) => u.state === "waiting" || (u.state === "active" && !u.finishing);
  const cancellable = (u) => (u.state === "waiting" || u.state === "paused" || u.state === "active") && !u.finishing;
  let maxUpload = 50e6; // the server says how much it can take
  const sizeLabel = () => (maxUpload > 1e9 ? "2000 MB" : "50 MB");
  const CHUNK_BYTES = 2 * 1024 * 1024; // each chunk is sent on its own, so a pause or dropped connection loses at most one chunk
  const authHeaders = (extra = {}) => ({ "X-Init-Data": initData, ...extra });
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  function setItem(item, state, note) {
    item.state = state;
    item.note = note;
    renderQueue();
  }

  function progressTo(item, offset) {
    item.progress = item.file.size ? Math.round((100 * offset) / item.file.size) : 100;
    if (item.state === "active") setItem(item, "active", `Uploading ${item.progress}%`);
  }

  // A fetch that retries a few times on network errors. Aborts (pause or cancel) are never retried.
  async function send(item, url, init = {}) {
    for (let attempt = 0; ; attempt += 1) {
      try {
        return await fetch(url, { ...init, signal: item.ctrl.signal });
      } catch (e) {
        if (e.name === "AbortError" || attempt >= Number(pref("retries") || 3)) throw e;
        await sleep(1000 * 2 ** attempt);
      }
    }
  }

  const readJson = async (res) => { try { return await res.json(); } catch (e) { return {}; } };

  // Removes the server's copy of an unfinished upload.
  function forgetRemote(item) {
    if (item.uploadId) {
      remembered(item, "");
      fetch(`/api/upload/${item.uploadId}`, { method: "DELETE", headers: authHeaders() }).catch(() => {});
      item.uploadId = null;
    }
  }

  function cancelUpload(item) {
    if (!cancellable(item)) return;
    if (item.state === "active") {
      item.state = "cancelled"; // set first, so the aborted request is not reported as a pause
      item.note = "Cancelled";
      forgetRemote(item);
      item.ctrl?.abort();
      renderQueue();
    } else {
      forgetRemote(item);
      setItem(item, "cancelled", "Cancelled");
    }
  }

  // Pausing keeps the server's copy, so resuming continues from the same byte.
  function pauseUpload(item) {
    if (!pausable(item)) return;
    item.paused = true;
    setItem(item, "paused", "Paused");
    item.ctrl?.abort();
  }

  function resumeUpload(item) {
    if (item.state !== "paused") return;
    item.paused = false;
    setItem(item, "waiting", "Waiting");
    pump();
  }

  function requeue(item, force) {
    item.force = force;
    item.paused = false;
    setItem(item, "waiting", "Waiting");
    pump();
  }

  function renderQueue() {
    const rows = queue.map((u) => {
      const btn = (text, fn) => h("button", { text, on: { click: fn } });
      const controls = [];
      if (pausable(u)) controls.push(btn("Pause", () => pauseUpload(u)));
      if (u.state === "paused") controls.push(btn("Resume", () => resumeUpload(u)));
      if (cancellable(u)) controls.push(btn("Cancel", () => cancelUpload(u)));
      if (u.state === "duplicate") controls.push(btn("Keep both", () => requeue(u, true)));
      if (retryable(u)) controls.push(btn("Retry", () => requeue(u, u.force)));
      return h("div", { className: "field upload-row" },
        h("div", { className: "label" }, h("span", { text: `${u.file.name} · ${u.folder} · ${u.note}` }),
          ["active", "paused", "done"].includes(u.state)
            ? h("progress", { max: "100", value: String(u.state === "done" ? 100 : u.progress || 0) }) : null),
        ...controls);
    });
    const all = [];
    const add = (show, text, fn) => { if (show) all.push(h("button", { text, on: { click: fn } })); };
    add(queue.some(pausable), "Pause all", () => queue.filter(pausable).forEach(pauseUpload));
    add(queue.some((u) => u.state === "paused"), "Resume all", () => queue.filter((u) => u.state === "paused").forEach(resumeUpload));
    add(queue.some(cancellable), "Cancel all", () => queue.filter(cancellable).forEach(cancelUpload));
    add(queue.some(retryable), "Retry failed", () => queue.filter(retryable).forEach((u) => requeue(u, u.force)));
    add(queue.some((u) => u.state === "done"), "Clear completed", () => {
      queue = queue.filter((u) => u.state !== "done");
      renderQueue();
    });
    queueBox.replaceChildren(h("div", { className: "actions" }, ...all), ...rows);
    const done = queue.filter((u) => u.state === "done").length;
    queueChip.hidden = !queue.length;
    queueChip.textContent = `Uploads ${done}/${queue.length}`;
  }

  // The session ID is remembered on this device, so picking the same file again resumes it.
  const resumeKey = (item) => `up:${item.file.name}:${item.file.size}:${item.file.lastModified}:${item.folder}`;
  function remembered(item, value) {
    try {
      if (value === undefined) return localStorage.getItem(resumeKey(item));
      if (value) localStorage.setItem(resumeKey(item), value);
      else localStorage.removeItem(resumeKey(item));
    } catch (e) { /* no storage: resuming still works while the app is open */ }
    return null;
  }

  // Sends one file: start a session, send its bytes in chunks, then store it.
  // Every step is idempotent, so a paused or failed file resumes from the position the server already has.
  async function sendFile(item) {
    item.ctrl = new AbortController();
    try {
      item.uploadId ||= remembered(item);
      if (!item.uploadId) {
        setItem(item, "active", "Starting");
        const res = await send(item, "/api/upload/start", {
          method: "POST", headers: authHeaders({ "Content-Type": "application/json" }),
          body: JSON.stringify({ name: item.file.name, size: item.file.size, folder: item.folder }) });
        const data = await readJson(res);
        if (!res.ok) return setItem(item, "failed", data.error || "Could not start the upload.");
        item.uploadId = data.id;
        remembered(item, data.id);
      }
      const id = item.uploadId;
      const status = await send(item, `/api/upload/${id}`, { headers: authHeaders() });
      if (status.status === 404) {
        item.uploadId = null;
        remembered(item, "");
        return setItem(item, "failed", "The upload expired. Retry to start it again.");
      }
      let offset = (await readJson(status)).received || 0;
      progressTo(item, offset);
      while (offset < item.file.size) {
        const res = await send(item, `/api/upload/${id}/chunk?offset=${offset}`, {
          method: "POST", headers: authHeaders({ "Content-Type": "application/octet-stream" }),
          body: item.file.slice(offset, offset + CHUNK_BYTES) });
        const data = await readJson(res);
        if (res.ok || res.status === 409) {
          offset = data.received;
          progressTo(item, offset);
        } else if (res.status === 404) {
          item.uploadId = null;
          return setItem(item, "failed", "The upload expired. Retry to start it again.");
        } else {
          return setItem(item, "failed", data.error || "Upload failed. Retry to resume.");
        }
      }
      item.finishing = true;
      setItem(item, "active", "Saving to Telegram...");
      let done;
      for (;;) {
        done = await send(item, `/api/upload/${id}/finish${item.force ? "?force=1" : ""}`, {
          method: "POST", headers: authHeaders({ "Content-Type": "application/json" }), body: "{}" });
        if (done.status !== 202) break; // 202: the server is still sending a large file
        await sleep(4000);
      }
      item.finishing = false;
      const data = await readJson(done);
      if (done.ok) { remembered(item, ""); return setItem(item, "done", "Done"); }
      if (done.status === 409 && data.received === undefined) return setItem(item, "duplicate", data.error || "Already stored.");
      if (done.status === 404) item.uploadId = null;
      return setItem(item, "failed", data.error || "Upload failed. Retry to resume.");
    } catch (e) {
      item.finishing = false;
      if (e.name === "AbortError") renderQueue(); // paused or cancelled: the state was already set
      else setItem(item, "failed", "Network error. Retry to resume.");
    } finally {
      item.ctrl = null;
    }
  }

  async function pump() {
    if (pumping) return;
    pumping = true;
    const tg = window.Telegram.WebApp;
    tg.enableClosingConfirmation?.();
    let item;
    while ((item = queue.find((u) => u.state === "waiting"))) await sendFile(item);
    pumping = false;
    tg.disableClosingConfirmation?.();
    setStatus("Upload finished.");
    reload();
  }

  function openUploads() {
    renderQueue();
    openScreen("Uploads", [queueBox]);
  }

  async function chooseUpload(files) {
    try {
      const { folders } = await (await api("/api/folders")).json();
      const pick = h("select", { "aria-label": "Destination folder" }, ...[...new Set(["Root", ...folders])].map((f) => h("option", { value: f, text: f })));
      const want = { Root: "Root", last: pref("lastdest") }[pref("updest")];
      pick.value = want === "Root" || folders.includes(want) ? want : state.path;
      let chosen = [...files];
      const list = h("div", {});
      const start = h("button", { className: "primary", text: "Start upload", on: { click: () => uploadFiles(chosen, pick.value || "Root") } });
      const draw = () => {
        list.replaceChildren(...chosen.map((f) => h("div", { className: "field" },
          h("div", { className: "label", text: `${f.name} · ${fmtSize(f.size) || "0 B"}` }),
          h("button", { text: "Remove", on: { click: () => { chosen = chosen.filter((x) => x !== f); draw(); } } }))));
        start.disabled = !chosen.length;
      };
      draw();
      openSheet("Upload to", [pick, list, start]);
    } catch (e) { showError(e); }
  }

  function uploadFiles(files, folder) {
    pref("lastdest", folder);
    files.forEach((file) => {
      const tooBig = file.size > maxUpload && maxUpload <= 1e9; // with MTProto, longer files are split
      queue.push({ file, folder, force: false, tooBig, uploadId: null, progress: 0, paused: false, finishing: false,
        state: tooBig ? "failed" : "waiting", note: tooBig ? `Over ${sizeLabel()}. Send it in the chat.` : "Waiting" });
    });
    openUploads();
    pump();
  }

  function openShareSheet(target) {
    const out = h("div", { className: "info" });
    const options = [["1", 1, "1 Hour"], ["24", 24, "1 Day"], ["168", 168, "7 Days"], ["once", 24, "One-time access"]];
    const radios = options.map(([value, hours, label], i) => {
      const input = h("input", { type: "radio", name: "share-expiry", value, checked: i === 1 });
      return { input, hours, once: value === "once", row: h("label", { className: "radio-row" }, input, h("span", { text: label })) };
    });
    const pass = h("input", { type: "password", maxlength: "64", autocomplete: "new-password", placeholder: "Password (optional)", "aria-label": "Link password" });
    const make = async () => {
      const choice = radios.find((r) => r.input.checked) || radios[1];
      try {
        const { url } = await postJson("/api/share", { ...target, hours: choice.hours, once: choice.once, password: pass.value });
        const copy = () => navigator.clipboard.writeText(url).then(() => setStatus("Link copied."), () => setStatus("Select the link to copy it."));
        const send = () => window.Telegram.WebApp.openTelegramLink("https://t.me/share/url?url=" + encodeURIComponent(url));
        out.replaceChildren(h("div", { className: "share-url", text: url }),
          h("div", { className: "actions" }, h("button", { className: "primary", text: "Copy", on: { click: copy } }),
            h("button", { text: "Send", on: { click: send } })));
      } catch (e) { out.textContent = e.message; }
    };
    openSheet("Share", [
      h("div", { className: "sheet-head" }, icon("share", 26), h("b", { text: "Create share link" }),
        h("small", { text: "Set an expiry time for the link" })),
      h("div", { className: "menu radios" }, ...radios.map((r) => r.row)),
      h("div", { className: "field" }, pass),
      h("div", { className: "actions" }, h("button", { className: "primary", text: "Create link", on: { click: make } }),
        h("button", { text: "Cancel", on: { click: closeSheet } })),
      out,
    ]);
  }

  // ---- save from a link ----
  function openSaveLink() {
    const input = h("input", { type: "url", inputmode: "url", autocomplete: "off", maxlength: "2000",
      placeholder: "https://example.com/file.pdf", "aria-label": "Link to save" });
    const out = h("div", { className: "info", role: "status" });
    const save = h("button", { className: "primary", text: "Save link", on: { click: () => run(false) } });
    const again = h("button", { text: "Save anyway", on: { click: () => run(true) } });
    again.hidden = true;
    let busy = false;
    async function run(force) {
      if (busy) return;
      const url = input.value.trim();
      again.hidden = true;
      if (!/^https?:\/\/\S+$/i.test(url)) { out.textContent = "Send a plain http or https link."; return; }
      busy = save.disabled = true;
      out.textContent = "Downloading. A large file can take a minute.";
      try {
        const data = await postJson("/api/save-link", { url, force });
        if (input.isConnected && !$("sheet").hidden) closeSheet();  // not some other sheet opened meanwhile
        toast(data.message, "Open folder", () => openFolder(data.folder));
        if (state.tab === "files") reload();
      } catch (e) {
        out.textContent = e.status === 409 ? `${e.message} Save it again anyway?` : e.message;
        again.hidden = e.status !== 409;
        if (!input.isConnected || $("sheet").hidden) showError(e);
      }
      busy = save.disabled = false;
    }
    input.addEventListener("input", () => { again.hidden = true; });
    input.addEventListener("keydown", (e) => { if (e.key === "Enter") run(false); });
    openSheet("Save from a link", [
      h("div", { className: "sheet-head" }, icon("link", 26), h("b", { text: "Paste a link to a file" }),
        h("small", { text: "Up to 50 MB. It goes to the Inbox, or to the folder your sort rules pick." })),
      h("div", { className: "field" }, input),
      h("div", { className: "actions" }, save, again),
      out,
    ]);
    input.focus({ preventScroll: true });
  }

