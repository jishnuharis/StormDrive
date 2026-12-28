  // ---- folder icons and colour pickers ----
  Object.assign(ICONS, {
    heart: "M12 20s-8-5-8-11a4 4 0 018-2 4 4 0 018 2c0 6-8 11-8 11z",
    bookmark: "M7 4h10v17l-5-4-5 4z",
    flag: "M5 21V4h13l-3 4 3 4H5",
    tag: "M3 3h8l10 10-8 8L3 11zM7.5 7.5h.01",
    lock: "M5 11h14v10H5zM8 11V7a4 4 0 018 0v4",
    key: "M8 19a4 4 0 100-8 4 4 0 000 8M11 12l9-9M17 6l3 3",
    shield: "M12 3l8 3v6c0 5-4 8-8 9-4-1-8-4-8-9V6z",
    bell: "M6 16V10a6 6 0 0112 0v6l2 2H4zM10 21h4",
    briefcase: "M3 8h18v12H3zM9 8V4h6v4M3 13h18",
    book: "M5 4h14v16H7a2 2 0 01-2-2zM5 18a2 2 0 012-2h12",
    graduation: "M2 9l10-5 10 5-10 5zM6 11v5c3 3 9 3 12 0v-5M22 9v6",
    pencil: "M3 21l1-5L16 4l4 4L8 20z",
    clipboard: "M9 3h6v4H9zM9 5H5v16h14V5h-4M9 12h6M9 16h4",
    calculator: "M5 3h14v18H5zM8 7h8M8 12h.01M12 12h.01M16 12h.01M8 17h.01M12 17h.01M16 17h.01",
    calendar: "M4 5h16v16H4zM4 10h16M8 3v4M16 3v4",
    clock: "M12 21a9 9 0 100-18 9 9 0 000 18M12 7v5h5",
    mail: "M3 5h18v14H3zM3 6l9 7 9-7",
    chat: "M4 4h16v12H10l-5 4v-4H4z",
    phone: "M7 2h10v20H7zM11 18h2",
    camera: "M3 7h4l2-3h6l2 3h4v13H3zM12 17a4 4 0 100-8 4 4 0 000 8",
    music: "M9 17V4l10 3M9 17a3 3 0 11-6 0 3 3 0 016 0",
    headphones: "M4 18v-6a8 8 0 0116 0v6M4 14h4v6H4zM16 14h4v6h-4z",
    mic: "M9 6a3 3 0 016 0v5a3 3 0 01-6 0zM5 11a7 7 0 0014 0M12 18v3",
    film: "M4 4h16v16H4zM8 4v16M16 4v16M4 9h4M4 15h4M16 9h4M16 15h4",
    tv: "M3 7h18v13H3zM8 3l4 4 4-4",
    gamepad: "M6 7h12a4 4 0 014 4v3a3 3 0 01-5 2l-2-2H9l-2 2a3 3 0 01-5-2v-3a4 4 0 014-4zM7 10v4M5 12h4M16 11h.01M18 13h.01",
    palette: "M12 3a9 9 0 100 18c2 0 2-2 1-3s0-3 2-3h3c2 0 3-1 3-3 0-5-4-9-9-9zM7.5 11h.01M10 7.5h.01M15 7.5h.01",
    brush: "M20 4l-9 9M11 13c-4-1-6 1-6 4l-2 3c5 1 10 0 8-7",
    code: "M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16",
    terminal: "M3 4h18v16H3zM7 9l3 3-3 3M13 15h4",
    database: "M4 6c0-4 16-4 16 0s-16 4-16 0v12c0 4 16 4 16 0V6M4 12c0 4 16 4 16 0",
    cpu: "M6 6h12v12H6zM10 10h4v4h-4zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4",
    laptop: "M5 5h14v11H5zM2 19h20",
    globe: "M12 21a9 9 0 100-18 9 9 0 000 18M3 12h18M12 3c-5 5-5 13 0 18M12 3c5 5 5 13 0 18",
    map: "M3 6l6-3 6 3 6-3v15l-6 3-6-3-6 3zM9 3v15M15 6v15",
    location: "M12 21s7-6 7-12a7 7 0 00-14 0c0 6 7 12 7 12zM12 11a2 2 0 100-4 2 2 0 000 4",
    plane: "M22 2L11 13M22 2l-7 20-4-9-9-4z",
    car: "M4 17v-5l2-6h12l2 6v5zM4 12h16M7 17v3M17 17v3M7.5 14.5h.01M16.5 14.5h.01",
    bike: "M5.5 20a3.500 3.500 0 100-7 3.500 3.500 0 000 7M18.500 20a3.500 3.500 0 100-7 3.500 3.500 0 000 7M5.500 16.500L9 9h7l2.500 7.500M9 9l3 7.500L16 9M8 6h3",
    cart: "M3 4h3l3 12h10l2-8H7M10 20h.01M18 20h.01",
    bag: "M5 8h14l1 13H4zM9 10V6a3 3 0 016 0v4",
    wallet: "M3 6h15v3M3 6v14h18V9H3M16 14.500h2",
    money: "M3 6h18v12H3zM12 15a3 3 0 100-6 3 3 0 000 6M6 9h.01M18 15h.01",
    gift: "M4 11h16v10H4zM3 7h18v4H3zM12 7v14M12 7c-7 0-5-7 0 0 5-7 7 0 0 0",
    trophy: "M7 4h10v5a5 5 0 01-10 0zM7 6H4c0 3 1 4 3 4M17 6h3c0 3-1 4-3 4M12 14v6M8 20h8",
    medical: "M9 3h6v6h6v6h-6v6H9v-6H3V9h6z",
    fitness: "M4 8v8M7 5v14M17 5v14M20 8v8M7 12h10",
    food: "M6 3v7a2 2 0 004 0V3M8 3v18M17 21V3c-4 2-4 10 0 11",
    coffee: "M4 9h13v6a5 5 0 01-5 5H9a5 5 0 01-5-5zM17 11h1a3 3 0 010 6h-1M8 3v3M12 3v3",
    leaf: "M5 19C3 8 11 4 21 3c0 11-5 18-16 16M3 21l10-10",
    tree: "M12 3l6 8h-3l4 6H5l4-6H6zM12 17v4",
    sun: "M12 16a4 4 0 100-8 4 4 0 000 8M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2",
    moon: "M20 15A9 9 0 119 4a7 7 0 0011 11z",
    bolt: "M13 2L4 14h7l-1 8 10-13h-7z",
    bulb: "M9 17c0-3-3-4-3-8a6 6 0 0112 0c0 4-3 5-3 8zM9 21h6",
    rocket: "M12 2c4 3 5 9 3 15H9C7 11 8 5 12 2zM9 13l-4 4v4l4-4M15 13l4 4v4l-4-4M12 10h.01",
    tools: "M14 6a5 5 0 016-3l-3 3 1 3 3-1a5 5 0 01-7 5l-7 8-3-3 8-7a5 5 0 012-5z",
    archive: "M3 4h18v5H3zM5 9v11h14V9M10 13h4",
  });
  const BASE_ICONS = ["folder", "star", "photo", "audio", "document", "video"];
  const FOLDER_ICONS = [...BASE_ICONS,
    "heart", "bookmark", "flag", "tag", "lock", "key", "shield", "bell",
    "briefcase", "book", "graduation", "pencil", "clipboard", "calculator", "calendar", "clock",
    "mail", "chat", "phone", "camera", "music", "headphones", "mic", "film",
    "tv", "gamepad", "palette", "brush", "code", "terminal", "database", "cpu",
    "laptop", "globe", "map", "location", "plane", "car", "bike", "cart",
    "bag", "wallet", "money", "gift", "trophy", "medical", "fitness", "food",
    "coffee", "leaf", "tree", "sun", "moon", "bolt", "bulb", "rocket",
    "tools", "archive",
  ];

  // The preset dots plus one swatch that opens the device's colour chooser.
  function colorPicker(current, pick) {
    const box = h("div", { className: "picks colors" });
    const paint = (value) => {
      const custom = value.startsWith("#");
      const input = h("input", { type: "color", className: "dot custom", "aria-label": "Custom colour", title: "Custom colour" });
      if (custom) { input.value = value; input.dataset.on = "1"; }
      input.addEventListener("change", () => { paint(input.value); pick(input.value); });
      box.replaceChildren(...FOLDER_COLORS.map((c) => h("button", { className: "dot tone-" + c, "aria-label": c + " colour",
        "aria-pressed": String(c === value), on: { click: () => { paint(c); pick(c); } } })), input);
    };
    paint(current);
    return box;
  }

  // Six common icons, with the other 58 in a drop-down.
  function iconPicker(current, pick) {
    const buttons = [];
    const make = (name) => {
      const b = h("button", { className: "pick", "aria-label": name, "aria-pressed": String(name === current),
        on: { click: () => { buttons.forEach((x) => x.setAttribute("aria-pressed", String(x === b))); pick(name); } } }, icon(name, 22));
      buttons.push(b);
      return b;
    };
    const more = h("details", { className: "more-icons" }, h("summary", { text: "More icons" }),
      h("div", { className: "picks icons" }, ...FOLDER_ICONS.slice(BASE_ICONS.length).map(make)));
    more.open = !BASE_ICONS.includes(current);  // show the chosen icon
    return h("div", {}, h("div", { className: "picks icons" }, ...BASE_ICONS.map(make)), more);
  }
