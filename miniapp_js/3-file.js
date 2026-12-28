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
  let previewIds = [];
  async function showPreview(id) {
    const seq = ++viewSeq;
    try {
      const res = await api(`/api/preview/${id}`);
      const blob = await res.blob();
      if (seq !== viewSeq) return; // closed, or a newer picture was asked for
      if (previewUrl) URL.revokeObjectURL(previewUrl);
      previewUrl = URL.createObjectURL(blob);
      const name = document.querySelector(`.file[data-id="${id}"] .meta`)?.textContent || "Photo";
      const img = h("img", { className: "preview", src: previewUrl, alt: name, draggable: "false",
        tabindex: "0", role: "button", "aria-label": `Zoom ${name}`, "aria-pressed": "false" });
      const at = previewIds.indexOf(id);
      const prev = at < 0 ? undefined : previewIds[at - 1];
      const next = at < 0 ? undefined : previewIds[at + 1];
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
        const to = dx < 0 ? next : prev;
        if (to !== undefined) showPreview(to);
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
          e.stopPropagation(); // not the previous or next photo
          const limit = (d, size) => Math.max(-size * 0.75, Math.min(size * 0.75, d));
          pan = [limit(pan[0] + moves[e.key][0] * 40, img.offsetWidth), limit(pan[1] + moves[e.key][1] * 40, img.offsetHeight)];
          img.style.transform = `translate(${pan[0]}px, ${pan[1]}px) scale(2.5)`;
        }
      });
      const at2 = previewIds.indexOf(id);
      const bar = (glyph, label, to, run) => {
        const node = h("button", { className: "viewer-btn", "aria-label": label, on: { click: run || (() => showPreview(to)) } },
          icon(glyph, 22), h("small", { text: label }));
        if (!run && to === undefined) node.disabled = true;
        return node;
      };
      openScreen("Preview", [
        h("div", { className: "counter", text: at2 < 0 || previewIds.length < 2 ? "" : `${at2 + 1} / ${previewIds.length}` }),
        h("div", { className: "stage screen-stage" }, img),
        h("div", { className: "viewer-bar" },
          bar("back", "Previous", prev),
          bar("download", "Download", undefined, () => download(id)),
          bar("share", "Share", undefined, () => openShareSheet({ id })),
          bar("info", "File info", undefined, () => openFilePanel(id)),
          bar("forward", "Next", next))], { viewer: true });
      viewStep = (dir) => { const to = dir < 0 ? prev : next; if (to !== undefined) showPreview(to); };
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
      const media = h(tag, { className: "preview", controls: "", playsinline: "", preload: "metadata", src: url });
      media.autoplay = tag === "video" && pref("autoplay") === "on";
      closeMini();
      document.querySelectorAll("#sheet audio").forEach(killMedia);
      media.addEventListener("loadedmetadata", () => {
        const saved = Number(pref(`at:${id}`)) || 0;
        if (saved > 5 && saved < media.duration - 5) media.currentTime = saved;
      }, { once: true });
      media.addEventListener("timeupdate", () => { if (media.currentTime) pref(`at:${id}`, String(Math.floor(media.currentTime))); });
      media.dataset.name = document.querySelector(`.file[data-id="${id}"] .meta`)?.textContent || "";
      const speed = h("select", { "aria-label": "Playback speed" },
        ...[0.5, 0.75, 1, 1.25, 1.5, 2].map((v) => h("option", { value: String(v), text: `${v}x` })));
      speed.value = pref("speed") || "1";
      media.defaultPlaybackRate = media.playbackRate = Number(speed.value);
      speed.addEventListener("change", () => { media.defaultPlaybackRate = media.playbackRate = Number(speed.value); });
      const loop = h("button", { text: "Repeat off", on: { click: () => {
        media.loop = !media.loop;
        loop.textContent = media.loop ? "Repeat on" : "Repeat off";
      } } });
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
      const at = tag === "audio" ? audioIds.indexOf(id) : -1;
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
      if (tag === "video") {
        media.classList.add("player");
        media.removeAttribute("controls");
        openScreen("Video", [videoDeck(media), note, controls], { viewer: true });
      } else {
        openSheet("Player", [media, note, ...(playlist ? [playlist] : []), controls]);
      }
    } catch (e) { if (seq === viewSeq) showError(e); }
  }

  // Custom controls for the video page: big centre play button, seek bar, skip, mute and full screen.
  function videoDeck(media) {
    const clock = (t) => { t = Math.floor(Number(t) || 0); return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`; };
    const seek = h("input", { type: "range", min: "0", max: "1000", value: "0", className: "seek", "aria-label": "Seek" });
    const time = h("span", { className: "time", text: "0:00 / 0:00" });
    const toggle = () => (media.paused ? media.play().catch(() => {}) : media.pause());
    const big = h("button", { className: "vbig", "aria-label": "Play", on: { click: toggle } }, icon("play", 30));
    const playBtn = h("button", { className: "vbtn primary-round", "aria-label": "Play", on: { click: toggle } }, icon("play", 24));
    const skip = (d) => () => { media.currentTime = Math.max(0, Math.min(media.duration || 0, media.currentTime + d)); };
    const mute = h("button", { className: "vbtn", "aria-label": "Mute", on: { click: () => { media.muted = !media.muted; paint(); } } }, icon("sound", 22));
    const full = h("button", { className: "vbtn", "aria-label": "Full screen", on: { click: () => {
      const enter = media.requestFullscreen || media.webkitRequestFullscreen;
      if (enter) enter.call(media);
    } } }, icon("expand", 22));
    const deck = h("div", { className: "vdeck paused" }, media, big,
      h("div", { className: "vbar" }, time, seek,
        h("div", { className: "vrow" }, h("button", { className: "vbtn skip", "aria-label": "Back 10 seconds", on: { click: skip(-10) } }, "-10"),
          playBtn,
          h("button", { className: "vbtn skip", "aria-label": "Forward 10 seconds", on: { click: skip(10) } }, "+10"),
          mute, full)));
    const paint = () => {
      const total = media.duration || 0;
      deck.classList.toggle("paused", media.paused);
      playBtn.replaceChildren(icon(media.paused ? "play" : "pause", 24));
      mute.replaceChildren(icon(media.muted ? "mute" : "sound", 22));
      mute.classList.toggle("on", media.muted);
      time.textContent = `${clock(media.currentTime)} / ${clock(total)}`;
      if (!seek.matches(":active")) seek.value = String(total ? Math.round((1000 * media.currentTime) / total) : 0);
    };
    seek.addEventListener("input", () => { if (media.duration) media.currentTime = (Number(seek.value) / 1000) * media.duration; });
    ["play", "pause", "timeupdate", "loadedmetadata", "ended", "volumechange"].forEach((ev) => media.addEventListener(ev, paint));
    paint();
    return deck;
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

