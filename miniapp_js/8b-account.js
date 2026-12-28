  // ---- account, uploads, viewers, sharing and diagnostics settings ----
  const signedAt = () => Number(new URLSearchParams(window.Telegram.WebApp.initData).get("auth_date")) || 0;
  const minutesLeft = () => Math.max(0, Math.floor((signedAt() + 3600 - Date.now() / 1000) / 60));
  const sessionText = () => !signedAt() ? "Unknown" : minutesLeft() ? `${minutesLeft()} min left` : "Expired: reopen from the bot";
  if (signedAt() && minutesLeft() > 5) {
    setTimeout(() => setStatus("Your session ends in 5 minutes. Reopen the drive from the bot."), (signedAt() + 3300) * 1000 - Date.now());
  }
  const valueRow = (label, value, click) => h("button", { className: "setting", on: { click: click || (() => {}) } },
    h("span", { text: label }), h("small", { text: value }));
  const copyRow = (label, value) => valueRow(label, value, () => Promise.resolve()
    .then(() => navigator.clipboard.writeText(value)).then(() => setStatus(`${label} copied.`), () => setStatus(value)));
  function choiceRow(label, key, options, fallback) {
    const pick = h("select", { "aria-label": label }, ...options.map(([value, text]) => h("option", { value, text })));
    pick.value = pref(key) || fallback;
    pick.addEventListener("change", () => { pref(key, pick.value); applyPrefs(); });
    return h("div", { className: "setting" }, h("span", { text: label }), pick);
  }

  async function revokeAll() {
    try {
      const { files, folders } = await (await api("/api/shares")).json();
      const links = [...files.map((f) => ({ kind: "file", id: f.id })), ...folders.map((f) => ({ kind: "folder", path: f.path }))];
      if (!links.length) return setStatus("There are no active share links.");
      if (!await confirmBox(`Revoke all ${links.length} share links? They will stop working.`)) return;
      for (const link of links) await postJson("/api/shares/revoke", link);
      setStatus("All share links revoked.");
    } catch (e) { showError(e); }
  }

  async function cancelDownloads() {
    try {
      if (!await confirmBox("Cancel every download link and playback session? Anything playing may stop.")) return;
      await postJson("/api/downloads/cancel", {});
      playUrls.clear();
      renewed.clear();
      closeMini();
      document.querySelectorAll("video, audio").forEach(killMedia);  // or they would renew themselves
      setStatus("All downloads cancelled.");
    } catch (e) { showError(e); }
  }

  async function openDiagnostics() {
    const started = Date.now();
    let server = "Not reachable", links = "Unknown";
    try {
      const { files, folders } = await (await api("/api/shares")).json();
      server = `Connected (${Date.now() - started} ms)`;
      links = String(files.length + folders.length);
    } catch (e) { server = e.message || server; }
    openScreen("Diagnostics", [["Network", navigator.onLine ? "Online" : "Offline"], ["Server", server],
      ["Session", sessionText()], ["Active share links", links]].map(([k, v]) => h("div", { className: "info", text: `${k}: ${v}` })));
  }

  function extraSettings() {
    const user = window.Telegram.WebApp.initDataUnsafe.user || {};
    return [
      ...section("Account", [...(user.id ? [copyRow("Telegram ID", String(user.id))] : []),
        ...(user.username ? [copyRow("Username", "@" + user.username)] : []), valueRow("Session", sessionText())], "menu"),
      ...section("Uploads and viewers", [
        choiceRow("Upload destination", "updest", [["current", "Current folder"], ["Root", "Root"], ["last", "Last used"]], "current"),
        choiceRow("Upload retries", "retries", ["1", "2", "3", "5"].map((v) => [v, v]), "3"),
        choiceRow("Autoplay video", "autoplay", [["off", "Off"], ["on", "On"]], "off"),
        choiceRow("Image background", "imgbg", [["default", "Default"], ["light", "Light"], ["checker", "Checkerboard"]], "default")], "menu"),
      ...section("Sharing and diagnostics", [menuRow("link", "Revoke all links", revokeAll),
        menuRow("lock", "Cancel all downloads", cancelDownloads),
        menuRow("info", "Check connection", openDiagnostics)], "menu"),
    ];
  }

