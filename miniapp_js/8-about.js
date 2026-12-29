  // ---- About: the only page a visitor sees ----
  const CREATOR = { name: "Haris", telegram: "super_storm5", email: "sjishnuharis@gmail.com", github: "jishnuharis" };
  const ABOUT = {
    features: ["Folders, search, tags, notes and favourites", "Previews, audio and video playback, and a PDF viewer",
      "Share links that expire or work once", "Trash that keeps files for 30 days", "Daily database backups and storage analytics"],
    faq: [
      ["Where are my files kept?", "In a private Telegram group that only the owner controls. The bot keeps names, folders and tags in its own database."],
      ["Who can open the drive?", "Only the owner. Everyone else sees this page."],
      ["How large can a file be?", "With MTProto set up, uploads here have no fixed limit (files over 2000 MB are stored in parts). Otherwise the limit is 50 MB. Send larger files to the bot in the chat."],
      ["Can I recover a deleted file?", "Yes. It stays in Trash for 30 days, unless you delete it for good."],
      ["Why am I asked to reopen it?", "Sign-in lasts one hour. Open the drive from the bot again."],
      ["Can I run my own?", "Yes. StormDrive is open source under the MIT license."],
    ],
    news: ["Upload files over 2000 MB, stored in parts and shown as one file", "Resume an upload by picking the same file again within a day", "Keep several files offline at once, up to 500 MB each", "Bigger ZIP downloads that can resume", "Save a file from a web link, from the Files menu or with /save in the chat", "Keep favourites on this device to open them with no connection", "Share links can have a password, and show how often each was opened", "Download selected files or a folder as one ZIP", "Clean thumbnails with a duration badge on videos, music and voice notes", "Profile card with your Telegram photo, and this About page", "Text size now scales icons and spacing",
      "Storage analytics and Timeline open in their own screens", "Smaller header and tab bar, and a new Settings tab"],
    coming: ["Downloads that work reliably outside Telegram", "Bulk selection inside Timeline", "Viewing Trash beyond 500 files"],
  };
  function aboutBody() {
    const list = (items) => h("ul", { className: "about-card" }, ...items.map((t) => h("li", { text: t })));
    const tgApp = window.Telegram.WebApp;
    const copyEmail = async (e) => {
      const label = e.currentTarget.querySelector("span:not(.ico)");
      try { await navigator.clipboard.writeText(CREATOR.email); label.textContent = "Email copied"; }
      catch (err) { label.textContent = CREATOR.email; }
    };
    return [
      h("div", { className: "about-hero" }, icon("cloud", 40), h("b", { text: "StormDrive" }),
        h("p", { text: "A private cloud drive that stores your files in your own Telegram archive." })),
      h("h3", { text: "What it does" }), list(ABOUT.features),
      h("h3", { text: "Questions" }),
      h("div", { className: "menu faq" }, ...ABOUT.faq.map(([q, a]) => h("details", {}, h("summary", { text: q }), h("p", { text: a })))),
      h("h3", { text: "What’s new" }), list(ABOUT.news),
      h("h3", { text: "What’s coming" }), list(ABOUT.coming),
      h("h3", { text: "About the creator" }),
      h("div", { className: "about-card creator" }, h("b", { text: CREATOR.name }),
        h("small", { text: `@${CREATOR.telegram}` }), h("small", { text: CREATOR.email })),
      h("div", { className: "menu" },
        menuRow("share", "Message on Telegram", () => tgApp.openTelegramLink(`https://t.me/${CREATOR.telegram}`)),
        menuRow("copy", "Copy email address", copyEmail),
        menuRow("link", "Source code on GitHub", () => tgApp.openLink(`https://github.com/${CREATOR.github}/stormdrive`))),
    ];
  }
  const openAbout = () => openScreen("About StormDrive", aboutBody());

  let guest = false;
  function showGuest() {
    guest = true;
    document.body.classList.add("guest");
    openAbout();
    $("screen-body").append(h("div", { className: "info", text: "Is this your drive? Close it and reopen it from your bot." }));
  }

  let settingsQuery = "";
  const KEYWORDS = { "Default playback speed": "audio video", "Show file extensions": "filename", "Show file sizes": "display",
    "Clear playback positions": "history resume pdf page cache", "Reset preferences": "default", "Theme": "dark light",
    "Play next track": "repeat audio" };
  // Filters the rows in place; a section with no match hides with its heading.
  function settingsSearch() {
    const input = h("input", { type: "search", placeholder: "Search settings", "aria-label": "Search settings" });
    const none = h("div", { className: "info", text: "No settings match." });
    const apply = () => {
      settingsQuery = input.value;
      const q = input.value.trim().toLowerCase();
      let found = false;
      document.querySelectorAll("#view .menu").forEach((menu) => {
        const title = menu.previousElementSibling?.tagName === "H3" ? menu.previousElementSibling : null;
        let any = false;
        [...menu.children].forEach((row) => {
          const label = (row.querySelector("span") || row).textContent;
          const show = !q || `${title?.textContent} ${label} ${KEYWORDS[label] || ""}`.toLowerCase().includes(q);
          row.style.display = show ? "" : "none";
          any = any || show;
        });
        [menu, title].forEach((el) => { if (el) el.style.display = any ? "" : "none"; });
        found = found || any;
      });
      none.style.display = found ? "none" : "";
    };
    input.value = settingsQuery;
    input.addEventListener("input", apply);
    queueMicrotask(apply);  // after the rows are on the page
    return [input, none];
  }

  function moreView() {
    const user = window.Telegram.WebApp.initDataUnsafe.user || {};
    const who = [user.first_name, user.last_name].filter(Boolean).join(" ") || "StormDrive";
    const profile = profileCard(who, user.username);
    // Every control keeps itself in step with its stored value. A change updates those controls in
    // place, so nothing is rebuilt: the page keeps its scroll position and the pressed control keeps focus.
    const syncs = [];
    const track = (el, sync) => { syncs.push(sync); sync(); return el; };
    const syncAll = () => syncs.forEach((sync) => sync());
    settingsSync = syncAll;
    const set = (key, value) => { pref(key, value); applyPrefs(); syncAll(); };
    const toggle = (key, a, b) => () => set(key, pref(key) === a ? b : a);
    const flip = (label, key, on, off, fallback) => {
      const btn = h("button", { className: "setting", role: "switch", "data-k": key,
        on: { click: () => set(key, (pref(key) || fallback) === on ? off : on) } },
        h("span", { text: label }), h("span", { className: "switch" }));
      return track(btn, () => btn.setAttribute("aria-checked", String((pref(key) || fallback) === on)));
    };
    const custom = h("input", { type: "color", className: "swatch-custom", title: "Custom colour", "aria-label": "Custom accent colour",
      on: { change: (e) => setAccent(e.target.value) } });
    const accentRow = h("div", { className: "setting" }, h("span", { text: "Accent colour" }), h("div", { className: "swatches" },
      ...ACCENT_PRESETS.map(([name, hex]) => {
        const sw = h("button", { className: "swatch", title: name, "aria-label": name + " accent", style: `background:${hex}`,
          on: { click: () => setAccent(hex) } });
        return track(sw, () => sw.setAttribute("aria-pressed", String(hex === accentValue(pref("accent")))));
      }),
      track(custom, () => { custom.value = accentValue(pref("accent")); })));
    const themes = h("div", { className: "setting" }, h("span", { text: "Theme" }), h("div", { className: "segment" },
      ...[["system", "Auto"], ["light", "Light"], ["dark", "Dark"]].map(([v, text]) => {
        const b = h("button", { text, "data-k": "theme", on: { click: () => set("theme", v) } });
        return track(b, () => { const on = (pref("theme") || "dark") === v; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
      })));
    const segment = (label, key, options, fallback) => h("div", { className: "setting" }, h("span", { text: label }), h("div", { className: "segment" },
      ...options.map(([v, text]) => {
        const b = h("button", { text, "data-k": key, on: { click: () => set(key, v) } });
        return track(b, () => { const on = (pref(key) || fallback) === v; b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); });
      })));
    const order = h("select", { "aria-label": "Default sort" },
      ...[...$("sort").options].map((o) => h("option", { value: o.value, text: o.text })));
    track(order, () => { order.value = state.sort; });
    order.addEventListener("change", () => { pref("sort", order.value); applySort(); loadFolder(state.path); });
    const speed = h("select", { "aria-label": "Default playback speed" },
      ...[0.5, 0.75, 1, 1.25, 1.5, 2].map((v) => h("option", { value: String(v), text: `${v}x` })));
    track(speed, () => { speed.value = pref("speed") || "1"; });
    speed.addEventListener("change", () => pref("speed", speed.value));
    const clearPositions = menuRow("trash", "Clear playback positions", () => {
      try { Object.keys(localStorage).filter((k) => /^(at|pdf):/.test(k)).forEach((k) => localStorage.removeItem(k)); } catch (e) { /* nothing to clear */ }
      setStatus("Video, audio and PDF positions cleared.");
    });
    const clearStored = (label, key, done) => menuRow("trash", label, () => {
      try { localStorage.removeItem(key); } catch (e) { /* nothing to clear */ }
      setStatus(done);
    });
    return [
      profile,
      ...settingsSearch(),
      ...section("Manage", [menuRow("trash", "Trash", openTrash), menuRow("link", "Shared links", openShares),
        menuRow("copy", "Duplicate cleaner", openDuplicates), menuRow("folder", "All folders", openFolders), menuRow("recent", "Timeline", () => openTimeline())], "menu"),
      ...section("Storage", [menuRow("chart", "Storage analytics", () => openStorage()), menuRow("sliders", "Largest folders", openLargest), menuRow("recent", "Recently opened", () => openActivity("opened")), menuRow("download", "Download history", openDownloads), menuRow("cloud", "Backup status", openBackup)], "menu"),
      ...section("Appearance", [themes, accentRow,
        segment("Text size", "text", [["small", "Small"], ["default", "Medium"], ["large", "Large"]], "default"),
        flip("Grid layout", "view", "grid", "list", "list"),
        flip("High contrast", "contrast", "high", "default", "default"),
        flip("Reduce motion", "motion", "reduced", "default", "default"),
        flip("Show file extensions", "ext", "on", "off", "on"),
        flip("Show file sizes", "sizes", "on", "off", "on")], "menu"),
      ...section("Behaviour", [
        segment("Start screen", "start", [["home", "Home"], ["files", "Files"]], "home"),
        h("div", { className: "setting" }, h("span", { text: "Default sort" }), order),
        flip("Show thumbnails", "thumbs", "on", "off", "on"),
        flip("Ask before Trash", "confirm", "on", "off", "on"),
        flip("Play next track", "autonext", "on", "off", "on"),
        h("div", { className: "setting" }, h("span", { text: "Default playback speed" }), speed),
        flip("Haptics", "haptics", "on", "off", "on"),
        button("Reset preferences", () => {
          pref("accent", DEFAULT_ACCENT); pref("searches", "[]"); drawHistory();
          [["theme", "dark"], ["ext", "on"], ["sizes", "on"], ["speed", "1"], ["updest", "current"], ["retries", "3"], ["autoplay", "off"], ["imgbg", "default"], ["view", "list"], ["sort", "newest"], ["start", "home"], ["thumbs", "on"], ["confirm", "on"], ["autonext", "on"], ["haptics", "on"], ["text", "default"], ["contrast", "default"], ["motion", "default"]]
            .forEach(([k, v]) => pref(k, v));
          applyPrefs(); applySort(); loadFolder(state.path); syncAll();
        })], "menu"),
      ...extraSettings(),
      ...section("Privacy", [clearStored("Clear recent searches", "searches", "Recent searches cleared."),
        clearStored("Clear download history", "downloads", "Download history cleared."), clearPositions,
        menuRow("trash", "Remove offline files", offlineClear)], "menu"),
      h("div", { className: "menu" }, menuRow("info", "About StormDrive", openAbout)),
      h("div", { className: "info", text: "Back up and restore in the bot chat." }),
    ];
  }

  async function openDuplicates() {
    try {
      const { groups } = await (await api("/api/duplicates")).json();
      const boxes = [];
      const sets = [];
      const rows = groups.flatMap((g) => [h("h3", { text: `${g[0].name} · ${g.length} copies` }),
        ...g.map((f, i) => {
          const box = h("input", { type: "checkbox" });
          box.checked = i > 0;
          boxes.push([box, f]);
          (sets[g[0].id] ||= []).push(box);
          const thumb = h("div", { className: "thumb dup-thumb", "data-type": f.type }, icon(f.type, 20));
          loadThumb(f.id, thumb);
          return h("label", { className: "dup-row" }, box, thumb,
            h("span", { className: "dup-meta" }, h("b", { text: f.name }), h("small", { text: `${f.folder} · ${fmtSize(f.size) || "size unknown"}` })));
        })]);
      const clean = async () => {
        const chosen = boxes.filter(([b]) => b.checked).map(([, f]) => f);
        if (!chosen.length) return;
        if (Object.values(sets).some((set) => set.every((b) => b.checked))) {
          await confirmBox("Untick at least one copy of each file, so one is kept.");
          return;
        }
        const list = chosen.slice(0, 8).map((f) => `${f.folder}/${f.name}`).join("\n");
        if (!(await confirmBox(`Move ${chosen.length} ticked file(s) to Trash?\n${list}`.slice(0, 250)))) return;
        try {
          await inBatches("/api/trash", chosen.map((f) => f.id));
          openDuplicates();
        } catch (e) { showError(e); }
      };
      const total = h("div", { className: "info" });
      const count = () => {
        const chosen = boxes.filter(([b]) => b.checked);
        total.textContent = `${chosen.length} ticked · ${fmtSize(chosen.reduce((n, [, f]) => n + (f.size || 0), 0)) || "0 B"}`;
      };
      const keep = (newest) => () => {
        groups.forEach((g) => {
          const kept = [...g].sort((a, b) => String(a.stored_at).localeCompare(String(b.stored_at)))[newest ? g.length - 1 : 0];
          boxes.filter(([, f]) => g.includes(f)).forEach(([b, f]) => { b.checked = f !== kept; });
        });
        count();
      };
      boxes.forEach(([b]) => b.addEventListener("change", count));
      count();
      openScreen("Duplicate cleaner", rows.length ? [h("p", { className: "info", text: "Ticked copies go to Trash. Keep one." }), total,
        h("div", { className: "actions" }, button("Keep original", keep(false)), button("Keep newest", keep(true))),
        ...rows, h("button", { className: "primary", text: "Remove duplicates", on: { click: clean } })]
        : [emptyState("No duplicates found", "Every file in your drive is unique.")]);
    } catch (e) { showError(e); }
  }

  async function bulk(action, extra) {
    try {
      if (action === "rename") await postJson("/api/bulk", { action, ids: [...state.picked], ...extra });
      else await inBatches("/api/bulk", [...state.picked], { action, ...extra });
      closeSheet(); endSelecting(); refreshCards(); reload();
    } catch (e) { showError(e); closeSheet(); }
  }
  $("all-btn").addEventListener("click", () => {
    const root = state.tab === "files" ? $("files") : $("view");
    root.querySelectorAll(".file:not([hidden])").forEach((c) => state.picked.add(Number(c.dataset.id)));
    refreshCards(); updateBar();
  });
  $("fav-btn").addEventListener("click", () => state.picked.size && bulk("favourite"));
  $("rename-btn").addEventListener("click", () => {
    if (!state.picked.size) return;
    const input = h("input", { placeholder: "New name (numbered if several)", "aria-label": "New name" });
    openSheet("Rename", [input, button("Rename", () => bulk("rename", { name: input.value }))]);
  });
  $("copy-btn").addEventListener("click", async () => {
    if (!state.picked.size) return;
    try {
      const { folders } = await (await api("/api/folders")).json();
      openSheet("Copy to", folders.map((f) => button(f, () => bulk("copy", { dest: f }))));
    } catch (e) { showError(e); }
  });

  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
  document.addEventListener("dragover", (e) => e.preventDefault());
  document.addEventListener("drop", (e) => {
    e.preventDefault();
    const dropped = [...(e.dataTransfer?.files || [])];
    if (dropped.length && !guest) chooseUpload(dropped);
  });

