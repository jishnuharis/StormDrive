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
      openSheet("File", [
        h("div", { className: "filehead" }, picture,
          h("div", {}, h("b", { text: f.name }), h("small", { text: `${ext} · ${fmtSize(f.size) || "size unknown"}` }),
            h("div", { className: "tag-row" }, ...f.tags.map((t) => h("span", { className: "tag", text: t })))) ),
        h("div", { className: "tiles" },
          f.type === "photo" || f.type === "image" ? tile("photo", "Preview", () => showPreview(id)) : null,
          playable ? tile("play", "Play", () => playVideo(id, f.type === "video" ? "video" : "audio")) : null,
          tile("share", "Share", () => openShareSheet({ id })),
          /\.pdf$/i.test(f.name) ? tile("document", "View", () => showPdf(id, f.name)) : null,
          tile("download", "Download", () => download(id)),
          favBtn),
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

  function openMedia(id) {
    const item = mediaList.find((m) => m.id === id);
    if (item?.kind === "video" || item?.kind === "audio") return playVideo(id, item.kind);
    if (item?.kind === "pdf") return showPdf(id, item.name);
    return showPreview(id);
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

  async function showPreview(id) {
    const seq = ++viewSeq;
    try {
      const res = await api(`/api/preview/${id}`);
      const blob = await res.blob();
      if (seq !== viewSeq) return; // closed, or a newer file was asked for
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = URL.createObjectURL(blob);
      const name = mediaList.find((m) => m.id === id)?.name
        || document.querySelector(`.file[data-id="${id}"] .meta`)?.textContent || "Photo";
      const img = h("img", { className: "preview", src: previewUrl, alt: name, draggable: "false",
        tabindex: "0", role: "button", "aria-label": `Zoom ${name}`, "aria-pressed": "false" });
      const prevItem = neighbour(id, -1), nextItem = neighbour(id, 1);
      let start = null;
      let swiped = false;
      let pan = [0, 0];
      img.addEventListener("pointerdown", (e) => {
        start = [e.clientX, e.clientY]; swiped = false;
        if (img.classList.contains("zoom")) img.setPointerCapture(e.pointerId);
      });
      img.addEventListener("pointermove", (e) => {
        if (!start || !e.buttons || !img.classList.contains("zoom")) return;
        const dx = e.clientX - start[0], dy = e.clientY - start[1];
        if (Math.abs(dx) + Math.abs(dy) > 4) swiped = true;  // a drag is not a tap
        const limit = (d, size) => Math.max(-size * 0.75, Math.min(size * 0.75, d));
        img.classList.add("dragging");
        img.style.transform = `translate(${limit(pan[0] + dx, img.offsetWidth)}px, ${limit(pan[1] + dy, img.offsetHeight)}px) scale(2.5)`;
      });
      img.addEventListener("pointerup", (e) => {
        img.classList.remove("dragging");
        if (start && img.classList.contains("zoom") && swiped) {
          const at = new DOMMatrix(getComputedStyle(img).transform);
          pan = [at.m41, at.m42];
        }
        if (!start || img.classList.contains("zoom")) return;
        const dx = e.clientX - start[0];
        if (Math.abs(dx) < 60 || Math.abs(dx) < 2 * Math.abs(e.clientY - start[1])) return;
        swiped = true;
        const to = dx < 0 ? nextItem : prevItem;
        if (to) openMedia(to.id);
      });
      img.addEventListener("click", () => {
        if (swiped) return;
        pan = [0, 0];
        img.style.transform = "";
        img.setAttribute("aria-pressed", String(img.classList.toggle("zoom")));
      });
      // Enter or Space zooms. While zoomed, the arrow keys move around the photo.
      const moves = { ArrowLeft: [1, 0], ArrowRight: [-1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] };
      img.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          swiped = false;
          img.click();
        } else if (img.classList.contains("zoom") && moves[e.key]) {
          e.preventDefault();
          e.stopPropagation(); // not the previous or next file
          const limit = (d, size) => Math.max(-size * 0.75, Math.min(size * 0.75, d));
          pan = [limit(pan[0] + moves[e.key][0] * 40, img.offsetWidth), limit(pan[1] + moves[e.key][1] * 40, img.offsetHeight)];
          img.style.transform = `translate(${pan[0]}px, ${pan[1]}px) scale(2.5)`;
        }
      });
      const frame = h("div", { className: "yt photo-frame stage" }, img,
        h("div", { className: "yt-ui photo-ui" }, navButton(-1, prevItem), navButton(1, nextItem)));
      openScreen(name, [frame,
        optionRow(option("download", "Download", () => download(id), "primary"),
          option("share", "Share", () => openShareSheet({ id })),
          option("info", "File info", () => openFilePanel(id))),
        folderList(id)].filter(Boolean), { viewer: true });
      viewStep = (dir) => { const to = neighbour(id, dir); if (to) openMedia(to.id); }; // after openScreen, which clears it
    } catch (e) { if (seq === viewSeq) showError(e); }
  }

  async function playableUrl(id) {
    const { url } = await postJson("/api/stream-token", { id });
    // Check the link first, so a too-large file shows its message instead of a blank player.
    const check = await fetch(url, { headers: { Range: "bytes=0-0" } });
    if (!check.ok) throw new Error((await check.json().catch(() => ({}))).error || "This file cannot be played here.");
    return url;
  }

  async function playVideo(id, tag = "video") {
    const seq = ++viewSeq;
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
        const at = media.currentTime;
        try {
          media.src = await playableUrl(id);
          media.addEventListener("loadedmetadata", () => { media.currentTime = at; }, { once: true });
        } catch (e) { note.textContent = e.message; }
      });

      if (tag === "video") {
        const deck = videoDeck(media, neighbour(id, -1), neighbour(id, 1));
        openScreen(name || "Video", [deck,
          optionRow(speed, loop,
            option("download", "Download", () => download(id), "primary"),
            option("info", "File info", () => openFilePanel(id), "", true)),
          note,
          folderList(id)].filter(Boolean), { viewer: true });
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
    } catch (e) { if (seq === viewSeq) showError(e); }
  }

  // A YouTube-style player. The picture fills the frame and the controls float over it, fading while it plays.
  // A tap shows or hides them. A double tap on the left or right side skips 10 seconds. A click plays or pauses.
  // Full screen takes the whole frame, so the controls stay on screen.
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
    const flashEl = (side) => h("div", { className: `yt-flash ${side}` },
      h("div", { className: "yt-ring" }, icon(side === "left" ? "rewind" : "forward10", 30), h("b", { text: "10" })),
      h("small", { text: "10 seconds" }));
    const flashes = { left: flashEl("left"), right: flashEl("right") };
    const flashTimers = {};
    let hideTimer = null;
    let touch = false;
    let lastTap = { side: "", at: 0 };
    let tapTimer = null;
    const isFull = () => document.fullscreenElement === frame || document.webkitFullscreenElement === frame;

    // Shows the controls, and hides them again after a pause while the video is playing.
    const wake = () => {
      frame.classList.remove("idle");
      clearTimeout(hideTimer);
      if (!media.paused) hideTimer = setTimeout(() => { if (!media.paused && !seek.matches(":active")) frame.classList.add("idle"); }, 2500);
    };
    const toggle = () => { if (media.paused) media.play().catch(() => {}); else media.pause(); wake(); };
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
    function toggleFull() {
      if (isFull()) { (document.exitFullscreen || document.webkitExitFullscreen)?.call(document); return; }
      // An iPhone can only go full screen with its own player, so that is the fallback.
      const fallback = () => media.webkitEnterFullscreen?.();
      const enter = frame.requestFullscreen || frame.webkitRequestFullscreen;
      if (!enter) return fallback();
      try { const pending = enter.call(frame); if (pending?.catch) pending.catch(fallback); } catch (e) { fallback(); }
    }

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
        wake();
        return;
      }
      lastTap = { side, at: now };
      clearTimeout(tapTimer);
      // Wait a moment in case a second tap follows, so a double tap does not also play or pause.
      tapTimer = setTimeout(() => {
        lastTap = { side: "", at: 0 };
        if (!touch) return toggle();
        if (frame.classList.contains("idle")) wake();
        else if (!media.paused) frame.classList.add("idle");
      }, 260);
    });
    frame.addEventListener("pointerdown", (e) => { touch = e.pointerType === "touch"; wake(); });
    frame.addEventListener("pointermove", () => { if (!touch) wake(); });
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
    muteBtn.addEventListener("click", () => { media.muted = !media.muted; paint(); });
    fullBtn.addEventListener("click", toggleFull);
    seek.addEventListener("input", () => {
      if (media.duration) media.currentTime = (Number(seek.value) / 1000) * media.duration;
      wake();
    });

    const paint = () => {
      const total = media.duration || 0;
      frame.classList.toggle("paused", media.paused);
      if (media.paused) { frame.classList.remove("idle"); clearTimeout(hideTimer); }
      playBtn.replaceChildren(icon(media.paused ? "play" : "pause", 26));
      playBtn.setAttribute("aria-label", media.paused ? "Play" : "Pause");
      muteBtn.replaceChildren(icon(media.muted ? "mute" : "sound", 20));
      muteBtn.setAttribute("aria-label", media.muted ? "Unmute" : "Mute");
      fullBtn.replaceChildren(icon(isFull() ? "exit-fullscreen" : "expand", 20));
      fullBtn.setAttribute("aria-label", isFull() ? "Exit full screen" : "Full screen");
      time.textContent = `${clock(media.currentTime)} / ${clock(total)}`;
      const pct = total ? (100 * media.currentTime) / total : 0;
      seek.style.setProperty("--p", `${pct}%`);
      if (!seek.matches(":active")) seek.value = String(Math.round(pct * 10));
    };

    const ui = h("div", { className: "yt-ui" },
      h("div", { className: "yt-center" }, navButton(-1, prevItem), playBtn, navButton(1, nextItem)),
      h("div", { className: "yt-bottom" }, seek,
        h("div", { className: "yt-row" }, time, h("span", { className: "yt-spacer" }), muteBtn, fullBtn)));
    frame.append(media, flashes.left, flashes.right, tapzone, ui);
    ["play", "pause", "timeupdate", "loadedmetadata", "durationchange", "ended", "volumechange"]
      .forEach((ev) => media.addEventListener(ev, paint));
    media.addEventListener("play", wake);
    frame.addEventListener("fullscreenchange", paint);
    frame.addEventListener("webkitfullscreenchange", paint);
    paint();
    return frame;
  }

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

