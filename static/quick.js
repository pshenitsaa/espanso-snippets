const $ = (id) => document.getElementById(id);
const state = { items: [], index: 0, seq: 0, timer: null, busy: false };

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
  ));
}

function setStatus(text) {
  const el = $("status");
  el.textContent = text || "";
  clearTimeout(setStatus._t);
  if (text) setStatus._t = setTimeout(() => { el.textContent = ""; }, 1800);
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) throw new Error(`Ошибка ${res.status}`);
  return res.json();
}

function render() {
  const list = $("list");
  if (!state.items.length) {
    list.innerHTML = `<div class="empty">${$("q").value.trim() ? "Ничего не найдено" : "Сниппетов пока нет"}</div>`;
    return;
  }
  if (state.index >= state.items.length) state.index = state.items.length - 1;
  if (state.index < 0) state.index = 0;
  const popular = !$("q").value.trim() && (state.items[0]?.count || 0) > 0;
  const header = popular ? `<div class="section">Популярные</div>` : "";
  list.innerHTML = header + state.items.map((item, i) => `
    <div class="row ${i === state.index ? "active" : ""}" data-i="${i}">
      <div class="rank">${i + 1}</div>
      <div class="body">
        <div class="top">
          <span class="trigger">${escapeHtml(item.trigger || "(без триггера)")}</span>
          ${item.label ? `<span class="label">${escapeHtml(item.label)}</span>` : ""}
        </div>
        <div class="preview">${escapeHtml(item.preview || "")}</div>
      </div>
      <div class="meta">
        ${(item.tags || []).slice(0, 2).map((t) => `<span class="tag">${escapeHtml(t)}</span>`).join("")}
        ${item.count ? `<span class="count">${item.count}</span>` : ""}
      </div>
    </div>
  `).join("");
  list.querySelector(".row.active")?.scrollIntoView({ block: "nearest" });
}

async function refresh() {
  const seq = ++state.seq;
  const q = $("q").value.trim();
  try {
    const data = await api(`/api/quick?q=${encodeURIComponent(q)}&limit=40`);
    if (seq !== state.seq) return;
    state.items = data.items || [];
    state.index = 0;
    render();
  } catch (err) {
    if (seq !== state.seq) return;
    $("list").innerHTML = `<div class="empty">${escapeHtml(err.message)}</div>`;
  }
}

function snippetBody(snip) {
  const kind = snip.kind || "replace";
  return String(snip[kind] ?? snip.replace ?? snip.preview ?? "");
}

async function copy(text) {
  try {
    if (window.pywebview?.api?.copy && (await window.pywebview.api.copy(text))) return true;
  } catch { /* fallback */ }
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand("copy");
    area.remove();
    return ok;
  }
}

async function hide() {
  try { await window.pywebview?.api?.hide_quick?.(); } catch { /* ignore */ }
}

async function choose(edit = false) {
  if (state.busy) return;
  const item = state.items[state.index];
  if (!item) return;
  state.busy = true;
  try {
    if (edit) {
      await window.pywebview?.api?.open_editor?.(item.file, item.index);
      return;
    }
    const snip = await api(`/api/snippet?file=${encodeURIComponent(item.file)}&index=${item.index}`);
    const ok = await copy(snippetBody(snip));
    if (ok) {
      api("/api/usage", {
        method: "POST",
        body: JSON.stringify({ file: item.file, index: item.index }),
      }).catch(() => {});
    }
    setStatus(ok ? `Скопировано: ${item.trigger}` : "Не удалось скопировать");
    if (ok) setTimeout(hide, 160);
  } catch (err) {
    setStatus(err.message || "Ошибка");
  } finally {
    state.busy = false;
  }
}

function move(delta) {
  if (!state.items.length) return;
  state.index = (state.index + delta + state.items.length) % state.items.length;
  render();
}

window.quickOpen = function quickOpen() {
  state.openedAt = Date.now();
  $("q").value = "";
  state.items = [];
  state.index = 0;
  render();
  refresh();
  setTimeout(() => $("q").focus(), 30);
};

$("q").addEventListener("input", () => {
  clearTimeout(state.timer);
  state.timer = setTimeout(refresh, 70);
});

$("list").addEventListener("mousedown", (e) => {
  const row = e.target.closest(".row");
  if (!row) return;
  e.preventDefault();
  state.index = Number(row.dataset.i);
  render();
  choose(e.metaKey || e.ctrlKey);
});

document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    e.preventDefault();
    hide();
    return;
  }
  if (e.key === "ArrowDown") { e.preventDefault(); move(1); return; }
  if (e.key === "ArrowUp") { e.preventDefault(); move(-1); return; }
  if (e.key === "Enter") {
    e.preventDefault();
    choose(e.metaKey || e.ctrlKey);
  }
});

window.addEventListener("blur", () => {
  // при открытии WKWebView может на короткое время терять фокус — не закрываем палитру
  if (Date.now() - (state.openedAt || 0) > 400) hide();
});

if (/Linux/i.test(navigator.platform || navigator.userAgent || "")) {
  const kbd = document.querySelector(".input-row .kbd");
  if (kbd) kbd.textContent = "Alt+Shift+E";
  const editKbd = [...document.querySelectorAll(".footer kbd")].find((el) => el.textContent.includes("⌘"));
  if (editKbd) editKbd.textContent = "Ctrl+↵";
}

window.quickOpen();
