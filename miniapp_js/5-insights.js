  // ---- timeline and storage ----
  async function openTimeline(quiet) {
    try {
      const data = await (await api("/api/timeline")).json();
      const rows = data.quick.concat(data.months).map((p) =>
        menuRow("recent", `${p.label} (${p.count})`, () => showPeriod(p.key)));
      openScreen("Timeline", [h("div", { className: "menu" }, ...rows)], { self: () => openTimeline(true), quiet: quiet === true });
    } catch (e) { showError(e); }
  }

  async function showPeriod(key, shown = 60, quiet = false) {
    try {
      const url = `/api/timeline/files?key=${encodeURIComponent(key)}&sort=${state.sort}`;
      let data, files = [];
      do {
        data = await (await api(`${url}&offset=${files.length}`)).json();
        files = files.concat(data.files);
      } while (data.has_more && files.length < shown && data.files.length);
      const body = files.length
        ? [h("div", { className: "info", text: `${data.total} file(s)` }), h("div", { className: "grid" }, ...files.map((f) => fileCard(f, false)))]
        : [emptyState("Nothing stored in this period", "Pick another period.")];
      if (data.has_more) body.push(button("Load more", () => showPeriod(key, files.length + 60, true)));
      openScreen(data.title, body, { up: () => openTimeline(), self: () => showPeriod(key, shown, true), quiet });
    } catch (e) { showError(e); }
  }

  // A line of total stored bytes per day, from the daily size history.
  function trend(rows) {
    if (rows.length < 2) return h("div", { className: "info", text: "The history fills in one point a day." });
    const max = Math.max(...rows.map((r) => r.bytes)) || 1;
    const pts = rows.map((r, i) => `${(10 + (i * 300) / (rows.length - 1)).toFixed(1)},${(130 - (r.bytes * 110) / max).toFixed(1)}`).join(" ");
    const node = svg("svg", { viewBox: "0 0 320 140", class: "trend", role: "img", "aria-label": "Stored size over time" });
    node.append(svg("polyline", { points: pts, fill: "none", stroke: "currentColor", "stroke-width": 2.5, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    const [lx, ly] = pts.split(" ").pop().split(",");
    node.append(svg("circle", { cx: lx, cy: ly, r: 4, fill: "currentColor" }));
    return h("div", { className: "chart" }, node, h("small", { text: `${rows[0].day} to ${rows[rows.length - 1].day}` }));
  }
  async function openStorage(path = "Root", quiet = false) {
    try {
      const data = await (await api(`/api/storage?path=${encodeURIComponent(path)}`)).json();
      const total = data.size || 1;
      const types = data.types.map((t) => h("div", { className: "listrow" },
        h("div", { className: "label", text: t.type }),
        h("div", { className: "info", text: `${fmtSize(t.size)} (${Math.round((t.size * 100) / total)}%)` })));
      const folders = data.folders.map((f) => menuRow("folder",
        `${f.name} · ${f.count} file(s) · ${fmtSize(f.size) || "0 B"}`, () => openStorage(f.path)));
      const history = async (days) => (await (await api(`/api/size-history?days=${days}`)).json()).days;
      const chart = h("div", { className: "chart-wrap" }, trend(await history(30)));
      const periods = [["1M", 30], ["3M", 90], ["6M", 180], ["1Y", 365]];
      const pick = h("div", { className: "segment wide" }, ...periods.map(([label, days], i) => h("button", {
        text: label, className: i === 0 ? "on" : "", "aria-pressed": String(i === 0),
        on: { click: async () => {
          [...pick.children].forEach((b, j) => { b.classList.toggle("on", j === i); b.setAttribute("aria-pressed", String(j === i)); });
          try { chart.replaceChildren(trend(await history(days))); } catch (e) { showError(e); }
        } } })));
      openScreen(`Storage: ${data.path.split("/").join(" › ")}`, [
        hero({ size: data.size, types: data.types }),
        h("div", { className: "info", text: `${data.count} file(s) in this folder and its subfolders` }),
        button("Show in Files", () => { closeScreen(); openFolder(data.path); }),
        h("h3", { text: "By folder" }),
        folders.length ? h("div", { className: "menu" }, ...folders) : h("div", { className: "info", text: "No subfolders here." }),
        h("h3", { text: "By type" }), ...types,
        h("h3", { text: "Whole drive over time" }), pick, chart,
      ], { up: path === "Root" ? null : () => openStorage(parentOf(path)), self: () => openStorage(path, true), quiet });
    } catch (e) { showError(e); }
  }

  // ---- backup ----
  async function openBackup() {
    try {
      const data = await (await api("/api/activity")).json();
      const last = data.backups.find((b) => b.age);
      const status = h("div", { className: "info", role: "status" });
      const runBtn = h("button", { className: "primary", text: "Run backup" });
      runBtn.addEventListener("click", async () => {
        runBtn.disabled = true;
        status.textContent = "Taking a backup...";
        try {
          await postJson("/api/backup", {});
          status.textContent = "Backup sent to your chat.";
          openBackup();
        } catch (e) {
          status.textContent = "";
          showError(e);
        } finally { runBtn.disabled = false; }
      });
      openScreen("Backup", [
        h("div", { className: "backup-card" }, icon("cloud", 40),
          h("b", { text: last ? "Last backup" : "No backup yet" }),
          h("small", { text: last ? `${last.status} · ${last.age}` : "Run a backup to keep a copy in your chat." })),
        h("div", { className: "actions" }, runBtn, button("View history", () => openActivity("backups"))),
        status,
      ]);
    } catch (e) { showError(e); }
  }

  // ---- share links ----
  async function openShares(quiet) {
    try {
      const data = await (await api("/api/shares")).json();
      const row = (title, item, payload) => {
        const link = h("div", { className: "info" });
        const btn = (text, fn) => h("button", { text, on: { click: fn } });
        const copy = () => Promise.resolve().then(() => navigator.clipboard.writeText(item.url))
          .then(() => { link.textContent = "Link copied."; }, () => { link.textContent = item.url; });
        const expires = item.expires_at ? "expires " + String(item.expires_at).slice(0, 16).replace("T", " ") : "no expiry";
        return h("div", { className: "share-row" },
          h("div", { className: "label", text: title }),
          h("div", { className: "info", text: `${item.once ? "One-time link, " : ""}${item.protected ? "password, " : ""}${expires}, opened ${item.opens || 0} times` }),
          h("div", { className: "actions" }, btn("Copy link", copy),
            btn("Send", () => window.Telegram.WebApp.openTelegramLink("https://t.me/share/url?url=" + encodeURIComponent(item.url))),
            btn("Revoke", async () => {
              if (await confirmBox(`Revoke the link for ${title}? It will stop working.`.slice(0, 250))) revokeShare(payload);
            })),
          link);
      };
      const rows = [
        ...data.files.map((f) => row(f.name, f, { kind: "file", id: f.id })),
        ...data.folders.map((f) => row("Folder " + f.path.split("/").join(" › "), f, { kind: "folder", path: f.path })),
      ];
      if (!rows.length) rows.push(h("div", { className: "info", text: "No active links." }));
      rows.push(h("div", { className: "actions" },
        h("button", { text: "Revoked and used", on: { click: () => openActivity("ended", openShares) } }),
        h("button", { text: "Expired", on: { click: () => openActivity("expired", openShares) } })));
      openScreen("Share links", rows, { self: () => openShares(true), quiet: quiet === true });
    } catch (e) { showError(e); }
  }

  async function revokeShare(payload) {
    try {
      await postJson("/api/shares/revoke", payload);
      openShares();
    } catch (e) { showError(e); }
  }

