  // ---- file panel ----
  async function openFilePanel(id) {
    try {
      const res = await api(`/api/file/${id}`);
      const f = await res.json();
      const nameInput = h("input", { value: f.name, maxlength: "200", "aria-label": "File name" });
      const tagInput = h("input", { value: f.tags.join(", "), placeholder: "tag, another tag", "aria-label": "Tags, separated by commas" });
      const noteInput = h("textarea", { placeholder: "Note", "aria-label": "Note" }, f.note);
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
          await postJson("/api/favourite", { id, on: !f.favourite });
          f.favourite = !f.favourite;
          paintFav(f.favourite);
          if (!f.favourite && keepTile) { await offlineRemove(id); keepTile.refresh(); }
          reload();
        } catch (e) { showError(e); }
      });

      const picture = h("div", { className: "thumb panel-thumb" }, icon(f.type, 24), durationBadge(f.duration));
      loadThumb(id, picture);
      const tile = (glyph, label, run) => h("button", { className: "tile", on: { click: run } }, icon(glyph, 22), h("span", { text: label }));
      const paintFav = (on) => favBtn.replaceChildren(icon("star", 22), h("span", { text: on ? "Unfavourite" : "Favourite" }));
      favBtn.className = "tile";
      paintFav(f.favourite);
      const row = (label, value, ...body) => h("details", {},
        h("summary", {}, h("span", { text: label }), h("small", { text: value })), ...body);
      const kind = h("select", { "aria-label": "Type" }, ...[...new Set(["photo", "video", "document", "audio", "other", f.type])].map((v) => h("option", { value: v, text: v[0].toUpperCase() + v.slice(1) })));
      kind.value = f.type;
      kind.addEventListener("change", async () => {
        try { await postJson("/api/type", { id, type: kind.value }); reload(); openFilePanel(id); } catch (e) { showError(e); }
      });
      const ext = f.name.includes(".") ? f.name.split(".").pop().toUpperCase() : f.type;
      const facts = [["Folder", f.folder.split("/").join(" › ")], ["Size", fmtSize(f.size) || "Unknown"],
        ["Added", String(f.stored_at || "").slice(0, 10)],
        ...(f.duration ? [["Length", fmtDuration(f.duration)]] : [])];
      const playable = ["video", "audio", "music", "voice"].includes(f.type);
      const keepTile = offlineTile(f, () => paintFav(true));
      openSheet("File", [
        h("div", { className: "filehead" }, picture,
          h("div", {}, h("b", { text: f.name }), h("small", { text: `${ext} · ${fmtSize(f.size) || "size unknown"}` }),
            h("div", { className: "tag-row" }, ...f.tags.map((t) => h("span", { className: "tag", text: t })))) ),
        h("div", { className: keepTile ? "tiles wrap" : "tiles" },  // five or six buttons need two lines
          f.type === "photo" || f.type === "image" ? tile("photo", "Preview", () => showPreview(id)) : null,
          playable ? tile("play", "Play", () => playVideo(id, f.type === "video" ? "video" : "audio")) : null,
          tile("share", "Share", () => openShareSheet({ id })),
          /\.pdf$/i.test(f.name) ? tile("document", "View", () => showPdf(id, f.name)) : null,
          tile("download", "Download", () => download(id)),
          favBtn,
          keepTile),
        h("div", { className: "menu" },
          row("Rename", "", h("div", { className: "field" }, nameInput, h("button", { text: "Save name", on: { click: saveName } }))),
          row("Tags", f.tags.join(", ") || "None", h("div", { className: "field" }, tagInput, h("button", { text: "Save tags", on: { click: saveTags } }))),
          row("Note", f.note ? "Added" : "None", h("div", { className: "field" }, noteInput, h("button", { text: "Save note", on: { click: saveNote } }))),
          h("button", { text: "Move", on: { click: () => { closeSheet(); state.picked = new Set([id]); openPicker(); } } }),
          h("button", { text: "Copy", on: { click: () => { state.picked = new Set([id]); closeSheet(); $("copy-btn").click(); } } }),
          row("Type", f.type, h("div", { className: "field" }, kind)),
          h("button", { text: "Open in chat", on: { click: () => openFile(id) } })),
        h("dl", { className: "facts" }, ...facts.flatMap(([k, v]) => [h("dt", { text: k }), h("dd", { text: v })])),
        h("div", { className: "menu" }, h("button", { className: "danger", text: "Move to Trash", on: { click: () => trashOne(id) } })),
      ]);
    } catch (e) { showError(e); }
  }

  let previewUrl = null;
  let viewSeq = 0;
  let audioIds = [];
  let shuffle = false;
  let viewStep = null;
  let mediaList = [];  // previewable files in the folder the viewer was opened from, in order
  const MEDIA_LABEL = { photo: "Photo", video: "Video", audio: "Audio", pdf: "PDF" };
  const PLAY_TTL = 60 * 1000;      // a play link lasts 2 minutes on the server; reuse it for 1
  const RENEW_MS = 45 * 1000;
  const renewed = new Map();       // id -> when its play cookie was last issued
  const playUrls = new Map();      // id -> { promise, at } of a checked play link
  const previews = new Map();      // id -> promise of a preview's object URL

  // The viewer kind of a file, or "" when the viewer cannot open it.
  function mediaKind(f) {
    if (f.type === "photo" || f.type === "image") return "photo";
    if (f.type === "video") return "video";
    if (["audio", "music", "voice"].includes(f.type)) return "audio";
    return /\.pdf$/i.test(f.name) ? "pdf" : "";
  }

  // The previewable cards in a folder, read from the page, so the list, Previous and Next agree.
  function mediaListOf(root) {
    return [...root.querySelectorAll(".file[data-media]")].map((c) => ({
      id: Number(c.dataset.id),
      kind: c.dataset.media,
      name: c.querySelector(".meta")?.textContent || "",
      src: c.querySelector(".thumb img")?.getAttribute("src") || "",
    }));
  }

  function neighbour(id, step) {
    const at = mediaList.findIndex((m) => m.id === id);
    return at < 0 ? null : mediaList[at + step] || null;
  }

  // Stops the viewer's picture at once, so the old file does not keep playing while the next one loads.
  function markLoading() {
    document.querySelectorAll("#screen video").forEach(killMedia);
    document.querySelectorAll("#screen .yt").forEach((f) => f.classList.add("loading"));
  }
  function clearLoading() {
    document.querySelectorAll("#screen .yt.loading").forEach((f) => f.classList.remove("loading"));
  }

  function openMedia(id) {
    const item = mediaList.find((m) => m.id === id);
    if (item?.kind === "video" || item?.kind === "audio") return playVideo(id, item.kind);
    if (item?.kind === "pdf") return showPdf(id, item.name);
    return showPreview(id);
  }

  // Warms the files on either side, so Previous and Next open at once.
  // Counts a file as recently opened when a preview or the player opens it, not when it is only warmed.
  function markOpened(id) { postJson("/api/opened", { id }).catch(() => {}); }

  function prefetchAround(id) {
    [neighbour(id, -1), neighbour(id, 1)].forEach((item) => {
      if (!item) return;
      if (item.kind === "video" || item.kind === "audio") playableUrl(item.id).catch(() => {});
      else if (item.kind === "photo") previewBlob(item.id).catch(() => {});
    });
  }

  // An option chip. Icon-only chips keep their name in aria-label and title.
  const option = (glyph, label, run, cls = "", iconOnly = false) => h("button",
    { className: `opt ${cls} ${iconOnly ? "icon-only" : ""}`.trim(), ...(iconOnly ? { "aria-label": label, title: label } : {}), on: { click: run } },
    icon(glyph, 18), iconOnly ? null : h("span", { className: "opt-label", text: label }));
  const optionRow = (...nodes) => h("div", { className: "player-options" }, ...nodes);

  // Previous and Next: round, semi-transparent buttons, dimmed when there is nothing that way.
  function navButton(step, item) {
    const label = step < 0 ? "Previous" : "Next";
    const node = h("button", { className: `yt-btn nav-${step < 0 ? "prev" : "next"}`, title: label,
      "aria-label": item ? `${label}: ${item.name}` : label,
      on: { click: () => { if (item) openMedia(item.id); } } }, icon(step < 0 ? "prev" : "next", 22));
    node.disabled = !item;
    return node;
  }

  // The previewable files in the same folder, with the one on screen marked.
  function folderList(currentId) {
    const at = mediaList.findIndex((m) => m.id === currentId);
    if (at < 0 || mediaList.length < 2) return null;
    const rows = mediaList.map((m) => h("button", { className: "media-row",
      ...(m.id === currentId ? { "aria-current": "true" } : {}), on: { click: () => openMedia(m.id) } },
      m.src ? h("img", { src: m.src, alt: "" }) : h("span", { className: "media-thumb" }, icon(m.kind, 20)),
      h("span", { className: "media-name", text: m.name }),
      h("small", { text: MEDIA_LABEL[m.kind] || "" })));
    return h("section", { className: "media-list", "aria-label": "Files in this folder" },
      h("h4", { text: `In this folder · ${at + 1} of ${mediaList.length}` }),
      h("div", { className: "media-rows" }, ...rows));
  }

  // The preview picture, fetched once and kept for the last few files, so going back is instant.
  function previewBlob(id) {
    if (previews.has(id)) return previews.get(id);
    const promise = api(`/api/preview/${id}`).then((res) => res.blob()).then((blob) => URL.createObjectURL(blob));
    previews.set(id, promise);
    promise.catch(() => { if (previews.get(id) === promise) previews.delete(id); });
    if (previews.size > 12) {
      const [oldId, oldPromise] = previews.entries().next().value;
      previews.delete(oldId);
      oldPromise.then((url) => URL.revokeObjectURL(url), () => {});
    }
    return promise;
  }

  async function showPreview(id) {
    const seq = ++viewSeq;
    exitAllFill();
    markLoading();
    try {
      const url = await previewBlob(id);
      if (seq !== viewSeq) return; // closed, or a newer file was asked for
      const name = mediaList.find((m) => m.id === id)?.name
        || document.querySelector(`.file[data-id="${id}"] .meta`)?.textContent || "Photo";
      const img = h("img", { className: "preview", src: url, alt: name, draggable: "false",
        tabindex: "0", role: "button", "aria-label": `Zoom ${name}`, "aria-pressed": "false" });
      const prevItem = neighbour(id, -1), nextItem = neighbour(id, 1);
      // Gestures: pinch or wheel to zoom, double tap to zoom in or out, drag to pan a zoomed picture,
      // and swipe left or right to move to the next or previous file when the picture is not zoomed.
      const MAX_ZOOM = 5;
      const view = { s: 1, x: 0, y: 0 };  // scale, and the offset from the centre of the frame in pixels
      const pointers = new Map();
      let gesture = null;     // { x, y, t, vx, vy, moved } for one finger
      let pinch = null;       // { d, s } when two fingers are down
      let lastTap = { x: 0, y: 0, t: 0 };
      const box = () => frame.getBoundingClientRect();
      const clampPan = () => {
        const b = box();
        const mx = Math.max(0, ((view.s - 1) * b.width) / 2), my = Math.max(0, ((view.s - 1) * b.height) / 2);
        view.x = Math.max(-mx, Math.min(mx, view.x));
        view.y = Math.max(-my, Math.min(my, view.y));
      };
      const paintView = (animate = false) => {
        img.style.transition = animate ? "transform .2s ease-out" : "none";
        img.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.s})`;
        img.classList.toggle("zoom", view.s > 1.01);
        img.setAttribute("aria-pressed", String(view.s > 1.01));
      };
      // Zooms to a scale, keeping the point (fx, fy), measured from the frame centre, where it was.
      const zoomTo = (scale, fx, fy, animate = false) => {
        const s2 = Math.max(1, Math.min(MAX_ZOOM, scale));
        if (s2 <= 1.01) { view.s = 1; view.x = 0; view.y = 0; }
        else {
          view.x = fx - (s2 * (fx - view.x)) / view.s;
          view.y = fy - (s2 * (fy - view.y)) / view.s;
          view.s = s2;
          clampPan();
        }
        paintView(animate);
      };
      const focal = (clientX, clientY) => {
        const b = box();
        return [clientX - b.left - b.width / 2, clientY - b.top - b.height / 2];
      };
      const pointDistance = () => {
        const [a, b] = [...pointers.values()];
        return Math.hypot(a.x - b.x, a.y - b.y);
      };
      const pointMid = () => {
        const [a, b] = [...pointers.values()];
        return [(a.x + b.x) / 2, (a.y + b.y) / 2];
      };
      img.addEventListener("pointerdown", (e) => {
        pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        img.setPointerCapture(e.pointerId);
        img.style.transition = "none";
        if (pointers.size === 1) {
          gesture = { x: e.clientX, y: e.clientY, t: Date.now(), vx: view.x, vy: view.y, moved: false };
        } else if (pointers.size === 2) {
          const [mx, my] = pointMid();
          pinch = { d: pointDistance(), s: view.s, mx, my };
          gesture = null;
        }
      });
      img.addEventListener("pointermove", (e) => {
        if (!pointers.has(e.pointerId)) return;
        pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (pinch && pointers.size === 2) {
          const [mx, my] = pointMid();
          const [fx, fy] = focal(mx, my);
          zoomTo(pinch.s * (pointDistance() / pinch.d), fx, fy);
          return;
        }
        if (gesture && pointers.size === 1) {
          const dx = e.clientX - gesture.x, dy = e.clientY - gesture.y;
          if (Math.abs(dx) + Math.abs(dy) > 6) gesture.moved = true;
          if (view.s > 1.01) {
            view.x = gesture.vx + dx;
            view.y = gesture.vy + dy;
            clampPan();
            paintView();
          }
        }
      });
      const endPointer = (e) => {
        if (!pointers.has(e.pointerId)) return;
        pointers.delete(e.pointerId);
        if (pinch) {
          if (pointers.size < 2) pinch = null;
          // A pinch that ends below the normal size settles back to it.
          if (view.s < 1.05) zoomTo(1, 0, 0, true);
          // The finger still down carries on as a drag from where it is now.
          if (pointers.size === 1) {
            const [p] = [...pointers.values()];
            gesture = { x: p.x, y: p.y, t: Date.now(), vx: view.x, vy: view.y, moved: true };
          }
          return;
        }
        if (!gesture || pointers.size > 0) return;
        const g = gesture;
        gesture = null;
        const dx = e.clientX - g.x, dy = e.clientY - g.y;
        if (!g.moved && Date.now() - g.t < 350) {
          // A tap. A second tap close to the first zooms in, or back out.
          const near = Math.hypot(e.clientX - lastTap.x, e.clientY - lastTap.y) < 30;
          if (Date.now() - lastTap.t < 320 && near) {
            lastTap = { x: 0, y: 0, t: 0 };
            if (view.s > 1.01) zoomTo(1, 0, 0, true);
            else { const [fx, fy] = focal(e.clientX, e.clientY); zoomTo(2.5, fx, fy, true); }
          } else {
            lastTap = { x: e.clientX, y: e.clientY, t: Date.now() };
          }
          return;
        }
        if (view.s <= 1.01 && Math.abs(dx) >= 60 && Math.abs(dx) > 2 * Math.abs(dy)) {
          const to = dx < 0 ? nextItem : prevItem;
          if (to) openMedia(to.id);
          return;
        }
        if (view.s > 1.01) { clampPan(); paintView(true); }
      };
      img.addEventListener("pointerup", endPointer);
      img.addEventListener("pointercancel", endPointer);
      const frame = h("div", { className: "yt photo-frame stage" }, img);
      // Mouse wheel (and a trackpad pinch) zooms around the pointer.
      frame.addEventListener("wheel", (e) => {
        e.preventDefault();
        const [fx, fy] = focal(e.clientX, e.clientY);
        zoomTo(view.s * (e.deltaY < 0 ? 1.15 : 1 / 1.15), fx, fy, false);
      }, { passive: false });
      // Keys: Enter or Space toggles the zoom, + and - zoom, and the arrow keys pan a zoomed picture.
      const moves = { ArrowLeft: [1, 0], ArrowRight: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };
      img.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          if (view.s > 1.01) zoomTo(1, 0, 0, true); else zoomTo(2.5, 0, 0, true);
        } else if (e.key === "+" || e.key === "=" || e.key === "-") {
          e.preventDefault();
          zoomTo(view.s * (e.key === "-" ? 1 / 1.25 : 1.25), 0, 0, true);
        } else if (view.s > 1.01 && moves[e.key]) {
          e.preventDefault();
          e.stopPropagation(); // not the previous or next file
          view.x += moves[e.key][0] * 40;
          view.y += moves[e.key][1] * 40;
          clampPan();
          paintView(true);
        }
      });
      openScreen(name, [frame,
        optionRow(option("download", "Download", () => download(id), "primary"),
          option("share", "Share", () => openShareSheet({ id })),
          option("info", "File info", () => openFilePanel(id), "", true)),
        folderList(id)].filter(Boolean), { viewer: true });
      viewStep = (dir) => { const to = neighbour(id, dir); if (to) openMedia(to.id); }; // after openScreen, which clears it
      prefetchAround(id);
      markOpened(id);
    } catch (e) { clearLoading(); if (seq === viewSeq) showError(e); }
  }

  // Asks the server for a play link and checks it, once. Kept for a while, so a file that is opened again starts at once.
  // Renews the cookie of every player that is still open, playing or paused.
  function renewPlay(id) {
    if (Date.now() - (renewed.get(id) || 0) < RENEW_MS) return;
    renewed.set(id, Date.now());
    postJson("/api/stream-token", { id }).catch(() => renewed.delete(id));
  }
  const renewOpenPlayers = () => document.querySelectorAll("video[data-id][src], audio[data-id][src]")
    .forEach((m) => renewPlay(Number(m.dataset.id)));
  setInterval(renewOpenPlayers, 15 * 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) renewOpenPlayers(); });

  function playableUrl(id) {
    const hit = playUrls.get(id);
    if (hit && Date.now() - hit.at < PLAY_TTL) return hit.promise;
    const promise = (async () => {
      const { url } = await postJson("/api/stream-token", { id });
      renewed.set(id, Date.now());
      // Check the link first, so a too-large file shows its message instead of a blank player.
      const check = await fetch(url, { headers: { Range: "bytes=0-0" } });
      if (!check.ok) throw new Error((await check.json().catch(() => ({}))).error || "This file cannot be played here.");
      check.body?.cancel?.();
      return url;
    })();
    playUrls.set(id, { promise, at: Date.now() });
    promise.catch(() => { if (playUrls.get(id)?.promise === promise) playUrls.delete(id); });
    return promise;
  }

  async function playVideo(id, tag = "video") {
    markOpened(id);
    const seq = ++viewSeq;
    if (tag !== "video") exitAllFill();
    const keepFill = tag === "video" && !!document.querySelector("#screen .yt.fill");
    markLoading();
    try {
      const url = await playableUrl(id);
      if (seq !== viewSeq) return;
      const name = mediaList.find((m) => m.id === id)?.name
        || document.querySelector(`.file[data-id="${id}"] .meta`)?.textContent || "";
      const media = h(tag, { className: tag === "video" ? "yt-video" : "preview", playsinline: "", preload: "metadata", src: url });
      if (tag === "audio") media.controls = true;
      media.autoplay = tag === "video" && pref("autoplay") === "on";
      closeMini();
      document.querySelectorAll("#sheet audio").forEach(killMedia);
      media.addEventListener("loadedmetadata", () => {
        const saved = Number(pref(`at:${id}`)) || 0;
        if (saved > 5 && saved < media.duration - 5) media.currentTime = saved;
      }, { once: true });
      media.addEventListener("timeupdate", () => { if (media.currentTime) pref(`at:${id}`, String(Math.floor(media.currentTime))); });
      media.dataset.name = name;
      media.dataset.id = String(id);
      // These fire while media plays, even when the phone slows the timer in the background.
      ["play", "timeupdate", "seeking"].forEach((type) => media.addEventListener(type, () => renewPlay(id)));
      media.addEventListener("playing", () => { retried = false; });
      const speed = h("select", { className: "opt", "aria-label": "Playback speed" },
        ...[0.5, 0.75, 1, 1.25, 1.5, 2].map((v) => h("option", { value: String(v), text: `${v}x` })));
      speed.value = pref("speed") || "1";
      media.defaultPlaybackRate = media.playbackRate = Number(speed.value);
      speed.addEventListener("change", () => { media.defaultPlaybackRate = media.playbackRate = Number(speed.value); });
      const paintLoop = () => {
        const label = media.loop ? "Repeat on" : "Repeat off";
        loop.classList.toggle("on", media.loop);
        loop.setAttribute("aria-pressed", String(media.loop));
        if (loop.querySelector(".opt-label")) loop.querySelector(".opt-label").textContent = label;
        else loop.setAttribute("aria-label", label);
      };
      const loop = option("repeat", "Repeat off", () => { media.loop = !media.loop; paintLoop(); }, "", tag === "video");
      paintLoop();
      const note = h("div", { className: "info" });
      let retried = false;
      media.addEventListener("error", async () => {
        if (!media.getAttribute("src")) return; // the player was closed
        if (retried) { note.textContent = "Cannot play this here. The format may not be supported; try Download."; return; }
        retried = true; // the link may have expired: get a new one and resume
        const at = media.currentTime, wasPlaying = !media.paused;
        try {
          playUrls.delete(id);  // the saved link is the one that just failed
          media.src = await playableUrl(id);
          media.addEventListener("loadedmetadata", () => {
            media.currentTime = at;
            if (wasPlaying) media.play().catch(() => {});
          }, { once: true });
        } catch (e) { note.textContent = e.message; }
      });

      if (tag === "video") {
        const deck = videoDeck(media, neighbour(id, -1), neighbour(id, 1));
        if (keepFill) deck.classList.add("fill");  // Previous and Next keep full screen on
        openScreen(name || "Video", [deck,
          optionRow(speed, loop,
            option("download", "Download", () => download(id), "primary"),
            option("info", "File info", () => openFilePanel(id), "", true)),
          note,
          folderList(id)].filter(Boolean), { viewer: true });
        prefetchAround(id);
        return;
      }

      // Audio stays in the sheet, with its own previous, next and shuffle.
      const at = audioIds.indexOf(id);
      const go = (step) => {
        const others = audioIds.filter((x) => x !== id);
        const to = shuffle && step > 0 ? others[Math.floor(Math.random() * others.length)] : audioIds[at + step];
        if (to !== undefined) playVideo(to, "audio").then(() => document.querySelector("#sheet audio")?.play().catch(() => {}));
      };
      let playlist = null;
      if (at >= 0 && audioIds.length > 1) {
        const mix = h("button", { text: shuffle ? "Shuffle on" : "Shuffle off", on: { click: () => {
          shuffle = !shuffle;
          mix.textContent = shuffle ? "Shuffle on" : "Shuffle off";
        } } });
        playlist = h("div", { className: "actions" }, h("button", { text: "Previous", on: { click: () => go(-1) } }),
          h("button", { text: "Next", on: { click: () => go(1) } }), mix);
        media.addEventListener("ended", () => { if (media.closest("#mini") || pref("autonext") === "off") closeMini(); else go(1); });
      }
      const controls = h("div", { className: "actions" }, speed, loop,
        h("button", { className: "primary", text: "Download", on: { click: () => download(id) } }),
        h("button", { text: "File info", on: { click: () => openFilePanel(id) } }));
      openSheet("Player", [media, note, ...(playlist ? [playlist] : []), controls]);
    } catch (e) { clearLoading(); if (seq === viewSeq) showError(e); }
  }

  // The video player. The picture fills the frame and the controls float over it.
  // Controls stay for five seconds after the last tap, or until a tap on the empty picture hides them.
  // A double tap on the left or right side skips 10 seconds. The centre row plays, pauses, and moves between files.
  function videoDeck(media, prevItem, nextItem) {
    const clock = (t) => {
      t = Math.floor(Number(t) || 0);
      const hrs = Math.floor(t / 3600), mins = Math.floor((t % 3600) / 60), secs = String(t % 60).padStart(2, "0");
      return hrs ? `${hrs}:${String(mins).padStart(2, "0")}:${secs}` : `${mins}:${secs}`;
    };
    const frame = h("div", { className: "yt", tabindex: "0", "aria-label": "Video player" });
    const seek = h("input", { type: "range", min: "0", max: "1000", value: "0", className: "yt-seek", "aria-label": "Seek" });
    const time = h("span", { className: "yt-time", text: "0:00 / 0:00" });
    const playBtn = h("button", { className: "yt-btn yt-play" });
    const muteBtn = h("button", { className: "yt-btn yt-sm" });
    const fullBtn = h("button", { className: "yt-btn yt-sm" });
    const flashes = { left: flashEl("left"), right: flashEl("right") };
    const flashTimers = {};
    let hideTimer = null;
    let touch = false;
    let lastTap = { side: "", at: 0 };
    let tapTimer = null;
    const isFill = () => frame.classList.contains("fill");
    const onDevice = () => document.fullscreenElement === frame || document.webkitFullscreenElement === frame;
    const shown = () => !frame.classList.contains("idle");

    // The controls go after five seconds, unless the seek bar is being dragged.
    const hideSoon = () => {
      clearTimeout(hideTimer);
      hideTimer = setTimeout(() => { if (!seek.matches(":active")) frame.classList.add("idle"); }, 5000);
    };
    const showUi = () => { frame.classList.remove("idle"); hideSoon(); };
    const hideUi = () => { clearTimeout(hideTimer); frame.classList.add("idle"); };
    const toggleUi = () => (shown() ? hideUi() : showUi());
    const toggle = () => { if (media.paused) media.play().catch(() => {}); else media.pause(); showUi(); };
    const skip = (d) => { media.currentTime = Math.max(0, Math.min(media.duration || 0, media.currentTime + d)); };
    const flash = (side) => {
      const node = flashes[side];
      const total = (Number(node.dataset.n) || 0) + 10;
      node.dataset.n = String(total);
      node.querySelector("small").textContent = `${total} seconds`;
      node.classList.remove("show");
      void node.offsetWidth; // restart the fade
      node.classList.add("show");
      clearTimeout(flashTimers[side]);
      flashTimers[side] = setTimeout(() => { node.dataset.n = "0"; node.classList.remove("show"); }, 700);
    };

    // Full screen: the frame fills the page (works everywhere), and the device and Telegram go full screen too where they allow it.
    function enterFill() {
      frame.classList.add("fill");
      const enter = frame.requestFullscreen || frame.webkitRequestFullscreen;
      try { enter?.call(frame)?.catch?.(() => {}); } catch (e) { /* the page fill still applies */ }
      try { tg?.requestFullscreen?.(); } catch (e) { /* not in Telegram, or an older version */ }
      paint();
      showUi();
    }
    function exitFill() {
      frame.classList.remove("fill");
      if (onDevice()) (document.exitFullscreen || document.webkitExitFullscreen)?.call(document);
      try { tg?.exitFullscreen?.(); } catch (e) { /* as above */ }
      paint();
    }
    const toggleFull = () => (isFill() ? exitFill() : enterFill());
    // Leaving full screen on the device (Escape, or the system gesture) leaves the page fill too.
    const onFsChange = () => { if (!onDevice() && isFill()) exitFill(); else paint(); };

    const tapzone = h("div", { className: "yt-tap", "aria-hidden": "true" });
    tapzone.addEventListener("click", (e) => {
      const box = frame.getBoundingClientRect();
      const x = (e.clientX - box.left) / (box.width || 1);
      const side = x < 0.35 ? "left" : x > 0.65 ? "right" : "";
      const now = Date.now();
      if (side && side === lastTap.side && now - lastTap.at < 350) {
        clearTimeout(tapTimer);
        lastTap = { side: "", at: 0 };
        skip(side === "left" ? -10 : 10);
        flash(side);
        hideUi();  // the controls step aside, so the indicator stands alone
        return;
      }
      clearTimeout(tapTimer);
      lastTap = { side, at: now };
      if (!side) { lastTap = { side: "", at: 0 }; return toggleUi(); }
      // A side tap waits a moment in case a second tap follows.
      tapTimer = setTimeout(() => { lastTap = { side: "", at: 0 }; toggleUi(); }, 260);
    });
    frame.addEventListener("pointerdown", (e) => { touch = e.pointerType === "touch"; });
    frame.addEventListener("keydown", (e) => {
      const keys = { " ": toggle, k: toggle, ArrowLeft: () => skip(-5), ArrowRight: () => skip(5),
        m: () => { media.muted = !media.muted; paint(); }, f: toggleFull };
      const act = keys[e.key];
      if (!act) return;
      e.preventDefault();
      e.stopPropagation(); // the arrow keys seek here, not move to another file
      act();
      paint();
    });

    playBtn.addEventListener("click", toggle);
    muteBtn.addEventListener("click", () => { media.muted = !media.muted; paint(); showUi(); });
    fullBtn.addEventListener("click", toggleFull);
    seek.addEventListener("input", () => {
      if (media.duration) media.currentTime = (Number(seek.value) / 1000) * media.duration;
      showUi();
    });
    seek.addEventListener("pointerup", hideSoon);

    const paint = () => {
      const total = media.duration || 0;
      frame.classList.toggle("paused", media.paused);
      playBtn.replaceChildren(icon(media.paused ? "play" : "pause", 26));
      playBtn.setAttribute("aria-label", media.paused ? "Play" : "Pause");
      muteBtn.replaceChildren(icon(media.muted ? "mute" : "sound", 20));
      muteBtn.setAttribute("aria-label", media.muted ? "Unmute" : "Mute");
      fullBtn.replaceChildren(icon(isFill() ? "exit-fullscreen" : "expand", 20));
      fullBtn.setAttribute("aria-label", isFill() ? "Exit full screen" : "Full screen");
      time.textContent = `${clock(media.currentTime)} / ${clock(total)}`;
      const pct = total ? (100 * media.currentTime) / total : 0;
      seek.style.setProperty("--p", `${pct}%`);
      if (!seek.matches(":active")) seek.value = String(Math.round(pct * 10));
    };

    const ui = h("div", { className: "yt-ui" },
      h("div", { className: "yt-center" }, navButton(-1, prevItem), playBtn, navButton(1, nextItem)),
      h("div", { className: "yt-bottom" }, seek,
        h("div", { className: "yt-row" }, time, h("span", { className: "yt-spacer" }), muteBtn, fullBtn)));
    ui.addEventListener("pointerdown", () => { if (shown()) hideSoon(); });  // using a control keeps the bar up
    frame.append(media, flashes.left, flashes.right, tapzone, ui);
    ["play", "pause", "timeupdate", "loadedmetadata", "durationchange", "ended", "volumechange"]
      .forEach((ev) => media.addEventListener(ev, paint));
    frame.addEventListener("fullscreenchange", onFsChange);
    frame.addEventListener("webkitfullscreenchange", onFsChange);
    paint();
    showUi();
    return frame;
  }

  // The indicator for a double tap: the arrow with "10" in it, and the running total under it.
  function flashEl(side) {
    const glyph = svg("svg", { viewBox: "0 0 24 24", class: "yt-glyph", "aria-hidden": "true" });
    glyph.append(svg("path", { d: side === "left" ? REPLAY_10 : FORWARD_10, fill: "currentColor" }));
    const label = svg("text", { x: "12", y: "15.2", "text-anchor": "middle", "font-size": "6", "font-weight": "700", fill: "currentColor" });
    label.textContent = "10";
    glyph.append(label);
    return h("div", { className: `yt-flash ${side}` }, glyph, h("small", { text: "10 seconds" }));
  }

  // Leaves full screen for the viewer's frames and for Telegram, when they are no longer shown.
  function exitAllFill() {
    if (!document.querySelector(".yt.fill")) return;
    document.querySelectorAll(".yt.fill").forEach((f) => f.classList.remove("fill"));
    try { tg?.exitFullscreen?.(); } catch (e) { /* not in Telegram */ }
    if (document.fullscreenElement) document.exitFullscreen?.().catch(() => {});
  }

  const REPLAY_10 = "M12 5V1L7 6l5 5V7c3.31 0 6 2.69 6 6s-2.69 6-6 6-6-2.69-6-6H4c0 4.42 3.58 8 8 8s8-3.58 8-8-3.58-8-8-8z";
  const FORWARD_10 = "M18 13c0 3.31-2.69 6-6 6s-6-2.69-6-6 2.69-6 6-6v4l5-5-5-5v4c-4.42 0-8 3.58-8 8s3.58 8 8 8 8-3.58 8-8h-2z";

  const asks = () => pref("confirm") !== "off";

  async function trashOne(id) {
    if (asks() && !(await confirmBox("Move this file to Trash? It stays there for 30 days."))) return;
    try {
      await postJson("/api/trash", { ids: [id] });
      closeSheet();
      offerUndo("Moved to Trash.", [id]);
      reload();
    } catch (e) { showError(e); }
  }

