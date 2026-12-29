// Пишем JS-ошибки главного окна в server.log (видно в --doctor при диагностике белого экрана).
(() => {
  let sent = 0;
  const report = (message, source) => {
    if (sent >= 10) return;
    sent += 1;
    try {
      fetch("/api/client-error", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: String(message || "").slice(0, 800), source: String(source || "") }),
        keepalive: true,
      }).catch(() => {});
    } catch (_) {}
  };
  window.addEventListener("error", (e) => {
    report(e.message || e.type, `${e.filename || "inline"}:${e.lineno || 0}`);
  });
  window.addEventListener("unhandledrejection", (e) => {
    const r = e.reason;
    report((r && r.stack) || (r && r.message) || String(r), "unhandledrejection");
  });
})();

const BUILTIN_THEMES = [
  {
    name: "soft",
    colors: {
      background: "#ececef",
      foreground: "#1d1d1f",
      black: "#ffffff",
      red: "#d92d20",
      green: "#0a84ff",
      brown: "#b54708",
      blue: "#0a84ff",
      magenta: "#7c3aed",
      cyan: "#0e7490",
      white: "#6e6e73",
      light_black: "#6e6e73",
      light_green: "#0a84ff",
      selection: "#d6e8ff",
    },
  },
  {
    name: "linux",
    colors: {
      background: "#070907",
      foreground: "#b7f5c4",
      black: "#0c110d",
      red: "#ff6b6b",
      green: "#39ff6a",
      brown: "#e6c15a",
      blue: "#7aa2f7",
      magenta: "#bb9af7",
      cyan: "#7dcfff",
      white: "#d7ffd7",
      light_black: "#5f9a6c",
      light_green: "#7dff9a",
      selection: "#1f6b34",
    },
  },
  {
    name: "terminus",
    colors: {
      background: "#262626",
      foreground: "#ffffff",
      black: "#000000",
      red: "#cd0000",
      green: "#00cd00",
      brown: "#cdcd00",
      blue: "#0000ee",
      magenta: "#cd00cd",
      cyan: "#00cdcd",
      white: "#e5e5e5",
      light_black: "#7f7f7f",
      light_red: "#ff0000",
      light_green: "#00ff00",
      light_brown: "#ffff00",
      light_blue: "#5c5cff",
      light_magenta: "#ff00ff",
      light_cyan: "#00ffff",
      light_white: "#ffffff",
      selection: "#444444",
    },
  },
  {
    name: "amber",
    colors: {
      background: "#1a1208",
      foreground: "#ffcc66",
      black: "#24180a",
      red: "#ff6b4a",
      green: "#d4a017",
      brown: "#ffb347",
      light_black: "#a67c3d",
      light_green: "#ffd27a",
      selection: "#5a3b10",
    },
  },
  {
    name: "solarized-dark",
    colors: {
      background: "#002b36",
      foreground: "#839496",
      black: "#073642",
      red: "#dc322f",
      green: "#859900",
      brown: "#b58900",
      blue: "#268bd2",
      magenta: "#d33682",
      cyan: "#2aa198",
      white: "#eee8d5",
      light_black: "#586e75",
      light_green: "#93a1a1",
      selection: "#073642",
    },
  },
  {
    name: "solarized-light",
    colors: {
      background: "#fdf6e3",
      foreground: "#657b83",
      black: "#eee8d5",
      red: "#dc322f",
      green: "#859900",
      brown: "#b58900",
      blue: "#268bd2",
      magenta: "#d33682",
      cyan: "#2aa198",
      white: "#073642",
      light_black: "#93a1a1",
      light_green: "#586e75",
      selection: "#eee8d5",
    },
  },
  {
    name: "dracula",
    colors: {
      background: "#282a36",
      foreground: "#f8f8f2",
      black: "#21222c",
      red: "#ff5555",
      green: "#50fa7b",
      brown: "#f1fa8c",
      blue: "#bd93f9",
      magenta: "#ff79c6",
      cyan: "#8be9fd",
      white: "#f8f8f2",
      light_black: "#6272a4",
      light_green: "#50fa7b",
      selection: "#44475a",
    },
  },
  {
    name: "nord",
    colors: {
      background: "#2e3440",
      foreground: "#d8dee9",
      black: "#3b4252",
      red: "#bf616a",
      green: "#a3be8c",
      brown: "#ebcb8b",
      blue: "#81a1c1",
      magenta: "#b48ead",
      cyan: "#88c0d0",
      white: "#e5e9f0",
      light_black: "#4c566a",
      light_green: "#a3be8c",
      selection: "#434c5e",
    },
  },
  {
    name: "paper",
    colors: {
      background: "#f4f1ea",
      foreground: "#2b2b2b",
      black: "#e7e1d6",
      red: "#b42318",
      green: "#0f6e56",
      brown: "#8a5a12",
      light_black: "#6f675c",
      light_green: "#0f6e56",
      selection: "#ddd4c4",
    },
  },
];

function themeColors(theme) {
  return theme.theme_colors || theme.variables || theme.colors || theme;
}

function contrastInk(color) {
  const hex = String(color || "").replace("#", "");
  if (hex.length !== 6) return "#ffffff";
  const r = parseInt(hex.slice(0, 2), 16);
  const g = parseInt(hex.slice(2, 4), 16);
  const b = parseInt(hex.slice(4, 6), 16);
  const luma = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
  return luma > 0.62 ? "#111827" : "#ffffff";
}

function safeColor(value, fallback) {
  const color = String(value || "").trim();
  if (/^#(?:[0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(color)) return color;
  if (/^(?:rgba?|hsla?)\([0-9.,%\s]+\)$/i.test(color)) return color;
  if (/^[a-z]{3,20}$/i.test(color)) return color;
  return fallback;
}

function applyTheme(theme) {
  const c = themeColors(theme);
  const root = document.documentElement;
  const bg = safeColor(c.background || c.bg, "#f4f6f8");
  const ink = safeColor(c.foreground || c.ink, "#1f2933");
  const accent = safeColor(c.accent || c.light_green || c.green, "#2563eb");
  const muted = safeColor(c.muted || c.light_black || c.white, "#667085");
  const panel = safeColor(c.panel || c.black, bg);
  const line = safeColor(c.line || c.selection, muted);
  const danger = safeColor(c.danger || c.light_red || c.red, "#ff6b6b");
  const warn = safeColor(c.warn || c.light_brown || c.brown, "#e6c15a");
  const prompt = safeColor(c.prompt || c.accent || c.light_green, accent);
  const titlebar = safeColor(c.titlebar || c.panel || c.black, panel);
  const inputBg = safeColor(c.inputBg, bg);
  const selection = safeColor(c.selection, accent);
  root.style.setProperty("--bg", bg);
  root.style.setProperty("--panel", panel);
  root.style.setProperty("--ink", ink);
  root.style.setProperty("--muted", muted);
  root.style.setProperty("--line", line);
  root.style.setProperty("--accent", accent);
  root.style.setProperty("--accent-ink", contrastInk(accent));
  root.style.setProperty("--danger", danger);
  root.style.setProperty("--warn", warn);
  root.style.setProperty("--prompt", prompt);
  root.style.setProperty("--titlebar", titlebar);
  root.style.setProperty("--input-bg", inputBg);
  root.style.setProperty("--selection", selection);
  root.style.setProperty("--hover", selection);
  root.style.setProperty("--active", selection);
  document.body.style.background = bg;
  try {
    localStorage.setItem("espanso-snippets-theme", JSON.stringify({ name: theme.name || "custom", colors: c, source: theme.source || "" }));
  } catch (_) {
    // Недоступное/полное хранилище не должно ломать старт приложения.
  }
}

function loadSavedTheme() {
  try {
    const raw = localStorage.getItem("espanso-snippets-theme");
    if (!raw) {
      applyTheme(BUILTIN_THEMES[0]);
      return;
    }
    const saved = JSON.parse(raw);
    if (!saved?.name || saved.name === "linux") {
      applyTheme(BUILTIN_THEMES[0]);
      return;
    }
    if (saved.name === "soft") {
      applyTheme(BUILTIN_THEMES[0]);
      return;
    }
    applyTheme(saved);
  } catch {
    applyTheme(BUILTIN_THEMES[0]);
  }
}

loadSavedTheme();
