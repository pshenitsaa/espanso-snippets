const state = {
  status: null,
  snippets: [],
  duplicates: {},
  selected: null,
  creating: false,
  dirty: false,
  vars: [],
  tags: [],
  allTags: [],
  tagMeta: {},
  tagDraft: { symbol: "📌", color: "blue", selected: "" },
  scope: "all",
  tag: "",
  customThemes: [],
  themeCatalog: [],
  searchSeq: 0,
  view: "home",
  period: "all",
  stats: null,
  editorOpen: false,
  searchIndex: 0,
};

const $ = (id) => document.getElementById(id);

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `Ошибка ${res.status}`);
  return data;
}

function toast(text) {
  const el = $("toast");
  el.textContent = text;
  el.classList.remove("hidden");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.add("hidden"), 2200);
}

function setError(text) {
  const el = $("errorBanner");
  if (!el) return;
  if (!text) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = text;
  el.classList.remove("hidden");
}

function ruPlural(n, one, few, many) {
  const n10 = n % 10;
  const n100 = n % 100;
  if (n10 === 1 && n100 !== 11) return one;
  if (n10 >= 2 && n10 <= 4 && (n100 < 12 || n100 > 14)) return few;
  return many;
}

function fileOptions(selected) {
  const files = (state.status?.files || []).filter((f) => !f.package);
  const packages = (state.status?.files || []).filter((f) => f.package);
  const opts = [];
  for (const file of files) {
    opts.push(`<option value="${escapeAttr(file.id)}" ${file.id === selected ? "selected" : ""}>${escapeHtml(file.label)}</option>`);
  }
  if (packages.length) {
    opts.push(`<option disabled>Пакеты</option>`);
    for (const file of packages) {
      opts.push(`<option value="${escapeAttr(file.id)}" ${file.id === selected ? "selected" : ""}>${escapeHtml(file.label)}</option>`);
    }
  }
  return opts.join("");
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}
function escapeAttr(value) {
  return escapeHtml(value).replaceAll("'", "&#39;");
}

function triggerLabel(snip) {
  if (snip.all_triggers?.length) return snip.all_triggers.join(", ");
  return snip.regex || "(без триггера)";
}

function usageCount(snip) {
  const counts = state.stats?.counts || {};
  let total = 0;
  for (const trig of snip.all_triggers || []) total += counts[trig] || 0;
  if (snip.regex) total += counts[snip.regex] || 0;
  return total;
}

function isActiveSnippet(file, index) {
  return Boolean(
    state.selected &&
    !state.creating &&
    file &&
    state.selected.file === file &&
    state.selected.index === index
  );
}

const TAG_COLORS = ["red", "orange", "yellow", "green", "blue", "purple", "pink", "gray"];
const TAG_SYMBOLS = ["📌", "⭐", "🔥", "✅", "⚠️", "💬", "📧", "🔒", "💼", "🏠", "⚙️", "#", "@", "+", "/", "."];

function badgeHtml(items) {
  if (!items.length) return "";
  return `<div class="badges">${items.map((b) => `<span class="badge">${escapeHtml(b)}</span>`).join("")}</div>`;
}

function tagInfo(name) {
  const meta = state.tagMeta[name] || {};
  const color = TAG_COLORS.includes(meta.color) ? meta.color : "gray";
  return { color, symbol: meta.symbol || "" };
}

function tagMarkHtml(name) {
  const { color, symbol } = tagInfo(name);
  const icon = symbol
    ? `<span class="tag-symbol">${escapeHtml(symbol)}</span>`
    : `<span class="tag-dot"></span>`;
  return `<span class="tag-pill tag-${color}">${icon}<span>${escapeHtml(name)}</span></span>`;
}

function tagMarksHtml(tags) {
  if (!tags || !tags.length) return "";
  return `<div class="tag-marks">${tags.map((tag) => tagMarkHtml(tag)).join("")}</div>`;
}

function tagButtonHtml(name, extraClass, attrs) {
  const { color, symbol } = tagInfo(name);
  const icon = symbol
    ? `<span class="tag-symbol">${escapeHtml(symbol)}</span>`
    : `<span class="tag-dot"></span>`;
  return `<button type="button" class="tag-pill tag-${color} ${extraClass}" ${attrs}>${icon}<span>${escapeHtml(name)}</span></button>`;
}

function snippetBody(snip) {
  const kind = snip.kind || "replace";
  return String(snip[kind] ?? snip.replace ?? snip.preview ?? "");
}

function findSnippet(file, index) {
  return state.snippets.find((snip) => snip.file === file && snip.index === index) || null;
}

function snippetRow({ file, index, rank, title, preview, badges, tags, used, extra, active }) {
  const canOpen = Boolean(file);
  return `<div class="snippet-item ${active ? "active" : ""}" data-file="${escapeAttr(file || "")}" data-index="${index ?? ""}">
    <button type="button" class="row-main" data-copy ${canOpen ? "" : "disabled"}>
      <div class="rank-badge">${escapeHtml(String(rank))}</div>
      <div class="snippet-copy">
        <strong>${escapeHtml(title)}</strong>
        <span>${escapeHtml(preview || "")}</span>
        ${extra || ""}
        ${badgeHtml(badges || [])}
        ${tagMarksHtml(tags || [])}
      </div>
    </button>
    <div class="row-actions">
      ${used ? `<div class="count-badge">${used} ${ruPlural(used, "раз", "раза", "раз")}</div>` : ""}
      <button type="button" class="primary copy-btn" data-copy ${canOpen ? "" : "disabled"}>Копировать</button>
      <button type="button" class="ghost" data-edit ${canOpen ? "" : "disabled"}>Изменить</button>
    </div>
  </div>`;
}

async function copySnippet(file, index) {
  let snip = findSnippet(file, Number(index));
  if (!snip) {
    snip = await api(`/api/snippet?file=${encodeURIComponent(file)}&index=${index}`);
  }
  const text = snippetBody(snip);
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = document.createElement("textarea");
    area.value = text;
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
  }
  toast(`Скопировано: ${triggerLabel(snip)}`);
}

function renderCatalog() {
  const list = $("snippetList");
  const q = $("search").value;
  $("catalogCount").textContent = `${state.snippets.length} ${ruPlural(state.snippets.length, "сниппет", "сниппета", "сниппетов")}`;
  if (!state.snippets.length) {
    list.innerHTML = `<div class="empty-card">${q ? "Ничего не найдено." : "Сниппетов пока нет."}</div>`;
    return;
  }
  list.innerHTML = state.snippets
    .map((snip) => {
      const badges = [];
      if (snip.package) badges.push("пакет");
      if (snip.has_form) badges.push("форма");
      if (snip.has_choice) badges.push("выбор");
      if (snip.force_mode === "clipboard") badges.push("буфер");
      const used = usageCount(snip);
      return snippetRow({
        file: snip.file,
        index: snip.index,
        rank: (triggerLabel(snip)[0] || "·").toUpperCase(),
        title: triggerLabel(snip),
        preview: snip.preview || snip.label || snip.file,
        badges,
        tags: snip.tags || [],
        used,
        active: isActiveSnippet(snip.file, snip.index),
      });
    })
    .join("");
}

function filteredTop() {
  const items = state.stats?.top || [];
  const q = $("search").value.trim().toLowerCase().replaceAll("ё", "е");
  if (!q) return items;
  const tokens = q.split(/\s+/).filter(Boolean);
  return items
    .map((item) => {
      const symbols = (item.tags || []).map((tag) => tagInfo(tag).symbol).join(" ");
      const trigger = String(item.trigger || "").toLowerCase().replaceAll("ё", "е");
      const bare = trigger.replace(/^[:;#@/]+/, "");
      const hay = `${trigger} ${bare} ${item.preview || ""} ${item.label || ""} ${(item.tags || []).join(" ")} ${symbols}`.toLowerCase().replaceAll("ё", "е");
      let score = 0;
      for (const token of tokens) {
        const needle = token.replace(/^[:;#@/]+/, "");
        if (trigger === token || bare === needle) score += 120;
        else if (trigger.startsWith(token) || bare.startsWith(needle)) score += 90;
        else if (hay.includes(token) || hay.includes(needle)) score += 30;
        else return null;
      }
      return { item, score };
    })
    .filter(Boolean)
    .sort((a, b) => b.score - a.score)
    .map((entry) => entry.item);
}

function renderTop() {
  const list = $("topList");
  const items = filteredTop();
  const stats = state.stats || { total: 0, unique: 0, enabled: true };
  $("countLabel").textContent = `${stats.total || 0} ${ruPlural(stats.total || 0, "раскрытие", "раскрытия", "раскрытий")} · ${stats.unique || 0} ${ruPlural(stats.unique || 0, "триггер", "триггера", "триггеров")}`;
  const note = $("statsNote");
  if (!stats.enabled) {
    note.classList.remove("hidden");
    note.innerHTML = `Учёт использования выключен. Включите его, чтобы здесь появился рейтинг.<br><button type="button" class="primary" id="enableStatsBtn">Включить учёт</button>`;
  } else if (stats.error) {
    note.classList.remove("hidden");
    note.textContent = stats.error;
  } else if (!(stats.top || []).length) {
    note.classList.remove("hidden");
    note.innerHTML = `Пока нет раскрытий. Пользуйтесь сниппетами как обычно, и список заполнится сам. Все сниппеты можно открыть во вкладке «Все сниппеты».`;
  } else {
    note.classList.add("hidden");
    note.textContent = "";
  }
  if (!items.length) {
    list.innerHTML = `<div class="empty-card">${$("search").value.trim() ? "В рейтинге ничего не найдено." : "Рейтинг пока пуст."}</div>`;
    return;
  }
  const max = Math.max(...items.map((item) => item.count), 1);
  list.innerHTML = items
    .map((item) => {
      const width = Math.max(6, Math.round((item.count / max) * 100));
      const badges = [];
      if (item.package) badges.push("пакет");
      return snippetRow({
        file: item.file,
        index: item.index,
        rank: item.rank,
        title: item.trigger,
        preview: item.preview || item.label || (item.file ? item.file : "Этого триггера уже нет в файлах"),
        badges,
        tags: item.tags || [],
        used: item.count,
        extra: `<div class="usage-bar"><i style="width:${width}%"></i></div>`,
        active: isActiveSnippet(item.file, item.index),
      });
    })
    .join("");
}

function renderSearch() {
  const list = $("searchList");
  const q = $("search").value.trim();
  $("searchCount").textContent = q
    ? `${state.snippets.length} ${ruPlural(state.snippets.length, "сниппет", "сниппета", "сниппетов")} по запросу «${q}»`
    : "Поиск по всем сниппетам";
  if (!state.snippets.length) {
    list.innerHTML = `<div class="empty-card">Ничего не найдено.</div>`;
    return;
  }
  if (state.searchIndex >= state.snippets.length) state.searchIndex = 0;
  list.innerHTML = state.snippets
    .map((snip, i) => {
      const badges = [];
      if (snip.package) badges.push("пакет");
      return snippetRow({
        file: snip.file,
        index: snip.index,
        rank: i + 1,
        title: triggerLabel(snip),
        preview: snip.preview || snip.label || snip.file,
        badges,
        tags: snip.tags || [],
        used: usageCount(snip),
        active: i === state.searchIndex,
      });
    })
    .join("");
}

function renderLists() {
  const searching = Boolean($("search").value.trim());
  $("searchPanel").classList.toggle("hidden", !searching);
  $("homePanel").classList.toggle("hidden", searching || state.view !== "home");
  $("catalogPanel").classList.toggle("hidden", searching || state.view !== "catalog");
  $("viewBar").classList.toggle("hidden", searching);
  if (searching) renderSearch();
  else {
    renderTop();
    renderCatalog();
  }
}

function setView(view) {
  state.view = view;
  for (const tab of $("viewBar").querySelectorAll("[data-view]")) {
    tab.classList.toggle("active", tab.dataset.view === view);
  }
  renderLists();
}

function openDrawer() {
  state.editorOpen = true;
  $("editorPane").classList.add("open");
  $("editorPane").setAttribute("aria-hidden", "false");
  $("drawerBackdrop").classList.remove("hidden");
}

function closeDrawer() {
  if (state.dirty && !confirm("Есть несохранённые изменения. Закрыть редактор?")) return;
  state.editorOpen = false;
  state.dirty = false;
  $("editorPane").classList.remove("open");
  $("editorPane").setAttribute("aria-hidden", "true");
  $("drawerBackdrop").classList.add("hidden");
}

function fillFileSelects(selected) {
  $("fileFilter").innerHTML =
    `<option value="">Все файлы</option>` + fileOptions($("fileFilter").value);
  $("targetFile").innerHTML = fileOptions(selected || "base.yml");
}

function contentOf(snip) {
  const kind = snip.kind || "replace";
  return snip[kind] ?? snip.replace ?? "";
}

function showEditor(snip, creating = false) {
  state.selected = snip;
  state.creating = creating;
  state.dirty = false;
  state.vars = structuredClone(snip.vars || []);
  state.tags = [...(snip.tags || [])];
  state.tagDraft.selected = "";
  if (snip.tag_meta) state.tagMeta = { ...state.tagMeta, ...snip.tag_meta };
  renderTagEditor();
  $("emptyState").classList.add("hidden");
  $("editorForm").classList.remove("hidden");
  $("fileEyebrow").textContent = snip.file || "base.yml";
  $("editorTitle").textContent = creating ? "Новый сниппет" : triggerLabel(snip);
  $("trigger").value = (snip.all_triggers || []).join(", ");
  $("kind").value = snip.kind || "replace";
  $("content").value = contentOf(snip);
  $("label").value = snip.label || "";
  $("searchTerms").value = (snip.search_terms || []).join(", ");
  $("forceClipboard").checked = snip.force_mode === "clipboard";
  $("word").checked = !!snip.word;
  $("propagate").checked = !!snip.propagate_case;
  $("targetFile").innerHTML = fileOptions(snip.file || firstUserFile());
  $("packageBanner").classList.toggle("hidden", !snip.package);
  $("deleteBtn").classList.toggle("hidden", creating);
  $("duplicateBtn").classList.toggle("hidden", creating);
  updateDupBanner(snip);
  updateContentLabel();
  renderVars();
  renderLists();
  setError("");
  openDrawer();
}

function firstUserFile() {
  const files = state.status?.files || [];
  return files.find((f) => f.id === "base.yml")?.id || files.find((f) => !f.package)?.id || "base.yml";
}

function updateDupBanner(snip) {
  const hits = [];
  for (const trig of snip.all_triggers || []) {
    const dups = state.duplicates[trig] || [];
    if (dups.length > 1) hits.push(trig);
  }
  const el = $("dupBanner");
  if (!hits.length) {
    el.classList.add("hidden");
    return;
  }
  el.textContent = `Триггер повторяется: ${hits.join(", ")}. Espanso спросит, какой сниппет использовать.`;
  el.classList.remove("hidden");
}

function updateContentLabel() {
  const kind = $("kind").value;
  const labels = {
    replace: "Текст",
    markdown: "Markdown",
    html: "HTML",
    form: "Форма",
    image_path: "Путь к картинке",
  };
  $("contentLabel").textContent = labels[kind] || "Текст";
}

function renderVars() {
  const root = $("varsList");
  if (!state.vars.length) {
    root.innerHTML = `<p class="hint">Переменных нет.</p>`;
    return;
  }
  root.innerHTML = state.vars
    .map((v, i) => varCard(v, i))
    .join("");
}

function varCard(v, i) {
  const type = v.type || "echo";
  const typeNames = { date: "Дата", echo: "Текст", shell: "Команда", form: "Форма", choice: "Выбор", clipboard: "Буфер обмена" };
  let body = "";
  if (type === "date") {
    body = `<label class="field"><span>Формат</span><input data-var-param="${i}" data-key="format" value="${escapeAttr(v.params?.format || "%d.%m.%Y")}" /></label>`;
  } else if (type === "echo") {
    body = `<label class="field"><span>Текст</span><input data-var-param="${i}" data-key="echo" value="${escapeAttr(v.params?.echo || "")}" /></label>`;
  } else if (type === "shell") {
    body = `<label class="field"><span>Команда</span><input data-var-param="${i}" data-key="cmd" value="${escapeAttr(v.params?.cmd || "")}" /></label>`;
  } else if (type === "form") {
    const fields = v.params?.fields || {};
    const rows = Object.keys(fields)
      .map(
        (name) => `<div class="form-field-row">
          <input data-form-name="${i}" value="${escapeAttr(name)}" />
          <span class="hint">поле формы</span>
          <button type="button" class="ghost" data-del-field="${i}" data-name="${escapeAttr(name)}">Убрать</button>
        </div>`
      )
      .join("");
    body = `
      <label class="field"><span>Макет</span><textarea data-var-param="${i}" data-key="layout" rows="4">${escapeHtml(v.params?.layout || "")}</textarea></label>
      <div>${rows}</div>
      <button type="button" class="ghost" data-add-field="${i}">Добавить поле</button>
      <p class="hint">В макете используйте [[имя]]. В тексте сниппета: {{${escapeHtml(v.name || "form1")}.имя}}</p>
    `;
  } else if (type === "choice") {
    const values = v.params?.values || [];
    const rows = values
      .map(
        (c, ci) => `<div class="choice-row">
          <input data-choice-label="${i}" data-ci="${ci}" value="${escapeAttr(c.label || "")}" placeholder="Подпись" />
          <textarea data-choice-id="${i}" data-ci="${ci}" rows="3" placeholder="Текст варианта">${escapeHtml(c.id || "")}</textarea>
          <button type="button" class="ghost" data-del-choice="${i}" data-ci="${ci}">Убрать</button>
        </div>`
      )
      .join("");
    body = `${rows}<button type="button" class="ghost" data-add-choice="${i}">Добавить вариант</button>`;
  } else if (type === "clipboard") {
    body = `<p class="hint">Подставляет текущее содержимое буфера обмена.</p>`;
  } else {
    body = `<p class="hint">Тип ${escapeHtml(type)} сохранён как есть. Имя можно поменять, параметры лучше править только если понимаете YAML Espanso.</p>`;
  }
  return `<article class="var-card" data-var-index="${i}">
    <header>
      <strong>${escapeHtml(typeNames[type] || type)}</strong>
      <button type="button" class="ghost" data-del-var="${i}">Удалить</button>
    </header>
    <label class="field"><span>Имя</span><input data-var-name="${i}" value="${escapeAttr(v.name || "")}" /></label>
    ${body}
  </article>`;
}

function collectVarsFromDom() {
  for (const input of document.querySelectorAll("[data-var-name]")) {
    const i = Number(input.dataset.varName);
    if (state.vars[i]) state.vars[i].name = input.value.trim();
  }
  for (const input of document.querySelectorAll("[data-var-param]")) {
    const i = Number(input.dataset.varParam);
    const key = input.dataset.key;
    if (!state.vars[i]) continue;
    state.vars[i].params = state.vars[i].params || {};
    state.vars[i].params[key] = input.value;
  }
  for (const input of document.querySelectorAll("[data-choice-label]")) {
    const i = Number(input.dataset.choiceLabel);
    const ci = Number(input.dataset.ci);
    if (state.vars[i]?.params?.values?.[ci]) state.vars[i].params.values[ci].label = input.value;
  }
  for (const input of document.querySelectorAll("[data-choice-id]")) {
    const i = Number(input.dataset.choiceId);
    const ci = Number(input.dataset.ci);
    if (state.vars[i]?.params?.values?.[ci]) state.vars[i].params.values[ci].id = input.value;
  }
  const formCards = document.querySelectorAll(".var-card");
  for (const card of formCards) {
    const inputs = [...card.querySelectorAll("[data-form-name]")];
    if (!inputs.length) continue;
    const i = Number(inputs[0].dataset.formName);
    if (!state.vars[i]) continue;
    const next = {};
    for (const input of inputs) {
      const name = input.value.trim();
      if (name) next[name] = null;
    }
    state.vars[i].params = state.vars[i].params || {};
    state.vars[i].params.fields = next;
  }
}

function payloadFromForm() {
  collectVarsFromDom();
  const triggers = $("trigger").value
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  const kind = $("kind").value;
  const content = $("content").value;
  const payload = {
    file: $("targetFile").value,
    trigger: triggers[0] || "",
    triggers,
    kind,
    replace: kind === "replace" ? content : undefined,
    markdown: kind === "markdown" ? content : undefined,
    html: kind === "html" ? content : undefined,
    form: kind === "form" ? content : undefined,
    image_path: kind === "image_path" ? content : undefined,
    content,
    label: $("label").value,
    search_terms: $("searchTerms").value,
    word: $("word").checked,
    propagate_case: $("propagate").checked,
    force_mode: $("forceClipboard").checked ? "clipboard" : "",
    vars: state.vars.filter((v) => v.name && v.type),
    tags: state.tags,
    tag_meta: Object.fromEntries(state.tags.map((name) => [name, tagInfo(name)])),
  };
  if (!state.creating && state.selected) {
    payload.index = state.selected.index;
    payload.expected_triggers = state.selected.all_triggers;
    if (payload.file !== state.selected.file) {
      payload._moveFrom = { file: state.selected.file, index: state.selected.index, triggers: state.selected.all_triggers };
      payload._move_from_key = `${state.selected.file}\0${(state.selected.all_triggers || []).join("\0")}`;
      delete payload.index;
      delete payload.expected_triggers;
    }
  }
  return payload;
}

async function refreshStats() {
  const period = encodeURIComponent(state.period);
  const stats = await api(`/api/stats?period=${period}&count=500`);
  const counts = {};
  for (const item of stats.top || []) counts[item.trigger] = item.count;
  stats.counts = counts;
  state.stats = stats;
}

async function refresh(keepSelection = true) {
  const seq = ++state.searchSeq;
  state.status = await api("/api/status");
  const searching = Boolean($("search").value.trim());
  const q = encodeURIComponent($("search").value.trim());
  const file = encodeURIComponent(searching ? "" : $("fileFilter").value);
  const scope = encodeURIComponent(searching ? "all" : state.scope);
  const tag = encodeURIComponent(searching ? "" : state.tag);
  const data = await api(`/api/snippets?q=${q}&file=${file}&scope=${scope}&tag=${tag}`);
  if (seq !== state.searchSeq) return;
  state.snippets = data.snippets;
  state.duplicates = data.duplicates || {};
  state.allTags = data.tags || [];
  state.tagMeta = data.tag_meta || {};
  if (state.tag && !state.allTags.includes(state.tag)) {
    state.tag = "";
    return refresh(keepSelection);
  }
  try {
    await refreshStats();
  } catch {
    state.stats = { enabled: !!state.status.stats_enabled, total: 0, unique: 0, top: [], counts: {}, error: "Не удалось получить статистику" };
  }
  renderTagFilter();
  const running = state.status.espanso_running ? "Espanso работает" : "Espanso выключен";
  $("statusLine").textContent = `${running} · ${state.status.snippet_count} ${ruPlural(state.status.snippet_count, "сниппет", "сниппета", "сниппетов")}`;
  fillFileSelects(state.selected?.file);
  renderLists();
  if (keepSelection && state.editorOpen && state.selected && !state.creating) {
    const found = state.snippets.find(
      (s) => s.file === state.selected.file && s.all_triggers.join() === state.selected.all_triggers.join()
    ) || state.snippets.find((s) => s.file === state.selected.file && s.index === state.selected.index);
    if (found) {
      const full = await api(`/api/snippet?file=${encodeURIComponent(found.file)}&index=${found.index}`);
      showEditor(full, false);
    }
  }
}

async function openSnippet(file, index) {
  if (state.dirty && !confirm("Есть несохранённые изменения. Открыть другой сниппет?")) return;
  const snip = await api(`/api/snippet?file=${encodeURIComponent(file)}&index=${index}`);
  showEditor(snip, false);
}

function startNew() {
  if (state.dirty && !confirm("Есть несохранённые изменения. Создать новый сниппет?")) return;
  showEditor(
    {
      file: $("fileFilter").value && !$("fileFilter").value.startsWith("packages/") ? $("fileFilter").value : firstUserFile(),
      all_triggers: [""],
      kind: "replace",
      replace: "",
      vars: [],
      search_terms: [],
      tags: [],
    },
    true
  );
  $("trigger").focus();
}

async function saveCurrent(event) {
  event?.preventDefault();
  setError("");
  try {
    const payload = payloadFromForm();
    if (!payload.triggers.length) throw new Error("Укажите триггер");
    const moveFrom = payload._moveFrom;
    delete payload._moveFrom;
    const saved = await api("/api/snippet", {
      method: payload.index == null ? "POST" : "PUT",
      body: JSON.stringify(payload),
    });
    if (moveFrom) {
      const qs = new URLSearchParams({
        file: moveFrom.file,
        index: String(moveFrom.index),
      });
      for (const t of moveFrom.triggers || []) qs.append("triggers", t);
      await api(`/api/snippet?${qs.toString()}`, { method: "DELETE" });
    }
    state.dirty = false;
    toast("Сохранено. Espanso подхватит файл.");
    state.selected = saved;
    state.creating = false;
    await refresh(false);
    const full = await api(`/api/snippet?file=${encodeURIComponent(saved.file)}&index=${saved.index}`);
    showEditor(full, false);
  } catch (err) {
    setError(err.message);
  }
}

async function deleteCurrent() {
  if (!state.selected || state.creating) return;
  if (!confirm(`Удалить сниппет ${triggerLabel(state.selected)}?`)) return;
  const qs = new URLSearchParams({
    file: state.selected.file,
    index: String(state.selected.index),
  });
  for (const t of state.selected.all_triggers || []) qs.append("triggers", t);
  await api(`/api/snippet?${qs.toString()}`, { method: "DELETE" });
  state.selected = null;
  state.creating = false;
  state.dirty = false;
  $("editorForm").classList.add("hidden");
  $("emptyState").classList.remove("hidden");
  closeDrawer();
  toast("Сниппет удалён");
  await refresh(false);
}

function insertAtCursor(text) {
  const el = $("content");
  const start = el.selectionStart ?? el.value.length;
  const end = el.selectionEnd ?? el.value.length;
  el.value = el.value.slice(0, start) + text + el.value.slice(end);
  el.focus();
  el.selectionStart = el.selectionEnd = start + text.length;
  state.dirty = true;
}

function addVar(type) {
  collectVarsFromDom();
  const n = state.vars.length + 1;
  const base = { name: type === "form" ? `form${n}` : `${type}${n}`, type, params: {} };
  if (type === "date") base.params.format = "%d.%m.%Y";
  if (type === "echo") base.params.echo = "";
  if (type === "shell") base.params.cmd = "";
  if (type === "form") {
    base.params.layout = "Поле: [[field]]";
    base.params.fields = { field: null };
  }
  if (type === "choice") {
    base.params.values = [
      { label: "Вариант 1", id: "Текст 1" },
      { label: "Вариант 2", id: "Текст 2" },
    ];
  }
  state.vars.push(base);
  if (type !== "form" && type !== "choice") insertAtCursor(`{{${base.name}}}`);
  if (type === "choice") insertAtCursor(`{{${base.name}}}`);
  renderVars();
  $("varsPanel").open = true;
  state.dirty = true;
}

function parseTagInput(value) {
  return value
    .split(/[,\n]/)
    .map((part) => part.trim())
    .filter(Boolean);
}

function renderTagStyle() {
  const symbols = $("tagSymbols");
  const colors = $("tagColors");
  if (!symbols || !colors) return;
  symbols.innerHTML = TAG_SYMBOLS
    .map((symbol) => `<button type="button" class="tag-symbol-btn ${state.tagDraft.symbol === symbol ? "active" : ""}" data-tag-symbol="${escapeAttr(symbol)}" title="${escapeAttr(symbol)}">${escapeHtml(symbol)}</button>`)
    .join("");
  colors.innerHTML = TAG_COLORS
    .map((color) => `<button type="button" class="tag-color-btn tag-${color} ${state.tagDraft.color === color ? "active" : ""}" data-tag-color="${color}" title="${color}"><i></i></button>`)
    .join("");
}

function renderTagEditor() {
  const root = $("tagEditor");
  if (!root) return;
  renderTagStyle();
  if (!state.tags.length) {
    root.innerHTML = `<span class="hint">Тегов пока нет.</span>`;
    return;
  }
  root.innerHTML = state.tags
    .map((tag, i) => {
      const { color, symbol } = tagInfo(tag);
      const icon = symbol
        ? `<span class="tag-symbol">${escapeHtml(symbol)}</span>`
        : `<span class="tag-dot"></span>`;
      const selected = state.tagDraft.selected === tag ? "active" : "";
      return `<span class="tag-pill tag-${color} ${selected}"><button type="button" class="tag-select" data-select-tag="${escapeAttr(tag)}">${icon}<span>${escapeHtml(tag)}</span></button><button type="button" class="tag-x" data-del-tag="${i}" aria-label="Убрать тег">×</button></span>`;
    })
    .join("");
}

function renderTagFilter() {
  const html = !state.allTags.length
    ? ""
    : state.allTags
      .map((tag) => tagButtonHtml(tag, state.tag === tag ? "active" : "", `data-filter-tag="${escapeAttr(tag)}"`))
      .join("");
  const nav = $("tagNav");
  if (nav) {
    nav.innerHTML = html;
    nav.classList.toggle("hidden", !state.allTags.length);
  }
  const root = $("tagFilter");
  if (root) root.innerHTML = html;
}

async function saveTagMeta(name, meta) {
  const next = { color: meta.color, symbol: meta.symbol || "" };
  state.tagMeta[name] = next;
  try {
    const data = await api("/api/tags/meta", {
      method: "POST",
      body: JSON.stringify({ name, ...next }),
    });
    if (data.tag_meta) state.tagMeta = { ...state.tagMeta, ...data.tag_meta };
  } catch (err) {
    setError(err.message);
  }
  renderTagFilter();
  renderTagEditor();
  renderLists();
}

function applyDraftToSelected() {
  const name = state.tagDraft.selected;
  if (!name) return;
  saveTagMeta(name, { color: state.tagDraft.color, symbol: state.tagDraft.symbol });
}

function addTagsFromInput() {
  const input = $("tagInput");
  const next = parseTagInput(input.value);
  if (!next.length) return;
  for (const tag of next) {
    if (!state.tags.includes(tag)) state.tags.push(tag);
    if (!state.tagMeta[tag]) {
      state.tagMeta[tag] = { color: state.tagDraft.color, symbol: state.tagDraft.symbol };
    }
  }
  input.value = "";
  renderTagEditor();
  renderTagFilter();
  state.dirty = true;
}

function currentThemeName() {
  try {
    return JSON.parse(localStorage.getItem("espanso-snippets-theme") || "{}").name || "soft";
  } catch {
    return "soft";
  }
}

const THEME_LABELS = {
  soft: "Светлая",
  linux: "Терминал",
  terminus: "Terminus",
  amber: "Янтарная",
  "solarized-dark": "Solarized тёмная",
  "solarized-light": "Solarized светлая",
  dracula: "Dracula",
  nord: "Nord",
  paper: "Бумага",
};

function renderThemeList() {
  const themes = [...BUILTIN_THEMES, ...state.customThemes];
  const current = currentThemeName();
  $("themeList").innerHTML = themes
    .map((theme) => `<button type="button" class="${theme.name === current ? "active" : ""}" data-theme="${escapeAttr(theme.name)}">${escapeHtml(THEME_LABELS[theme.name] || theme.name)}</button>`)
    .join("");
  renderThemeCatalog();
}

function renderThemeCatalog() {
  const root = $("themeCatalog");
  if (!root) return;
  const q = ($("themeCatalogSearch")?.value || "").trim().toLowerCase();
  const current = currentThemeName();
  const items = state.themeCatalog.filter((theme) => !q || theme.name.toLowerCase().includes(q));
  if (!state.themeCatalog.length) {
    root.innerHTML = `<p class="hint">Загружаю темы Terminal...</p>`;
    return;
  }
  if (!items.length) {
    root.innerHTML = `<p class="hint">Такой темы нет в каталоге.</p>`;
    return;
  }
  root.innerHTML = items
    .map((theme) => `<button type="button" class="${theme.name === current ? "active" : ""}" data-remote-theme="${escapeAttr(theme.url)}" data-remote-name="${escapeAttr(theme.name)}">${escapeHtml(theme.name)}</button>`)
    .join("");
}

async function loadThemeCatalog() {
  try {
    const data = await api("/api/theme-catalog");
    state.themeCatalog = data.themes || [];
  } catch (err) {
    state.themeCatalog = [];
    if ($("themeCatalog")) $("themeCatalog").innerHTML = `<p class="hint">${escapeHtml(err.message)}</p>`;
    return;
  }
  renderThemeCatalog();
}

async function applyRemoteTheme(url, name) {
  const theme = await api(`/api/theme?url=${encodeURIComponent(url)}`);
  if (name && !theme.name) theme.name = name;
  await api("/api/themes", { method: "POST", body: JSON.stringify(theme) });
  await loadCustomThemes();
  applyTheme(theme);
  renderThemeList();
  toast(`Тема загружена: ${theme.name}`);
}

async function loadCustomThemes() {
  try {
    const data = await api("/api/themes");
    state.customThemes = data.themes || [];
  } catch {
    state.customThemes = [];
  }
}

function findTheme(name) {
  return [...BUILTIN_THEMES, ...state.customThemes].find((theme) => theme.name === name);
}

function bindListClicks(root) {
  root.addEventListener("click", (e) => {
    const row = e.target.closest(".snippet-item");
    if (!row) return;
    if (!row.dataset.file) {
      toast("Этого триггера уже нет среди сниппетов");
      return;
    }
    if (e.target.closest("[data-edit]")) {
      openSnippet(row.dataset.file, Number(row.dataset.index)).catch((err) => setError(err.message));
      return;
    }
    copySnippet(row.dataset.file, Number(row.dataset.index)).catch((err) => setError(err.message));
  });
}

function bind() {
  $("search").addEventListener("input", () => {
    state.searchIndex = 0;
    clearTimeout(refresh._t);
    refresh._t = setTimeout(() => refresh(false).catch((e) => setError(e.message)), 80);
  });
  $("fileFilter").addEventListener("change", () => refresh(false).catch((e) => setError(e.message)));
  $("viewBar").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-view]");
    if (!btn) return;
    setView(btn.dataset.view);
  });
  $("periodBar").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-period]");
    if (!btn) return;
    state.period = btn.dataset.period;
    for (const chip of $("periodBar").querySelectorAll("[data-period]")) {
      chip.classList.toggle("active", chip.dataset.period === state.period);
    }
    refreshStats()
      .then(() => renderLists())
      .catch((err) => setError(err.message));
  });
  $("statsNote").addEventListener("click", async (e) => {
    if (e.target.id !== "enableStatsBtn") return;
    try {
      await api("/api/stats/enable", { method: "POST", body: "{}" });
      toast("Учёт использования включён");
      await refresh(false);
      setView("home");
    } catch (err) {
      setError(err.message);
    }
  });
  $("scopeBar").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-scope]");
    if (!btn) return;
    state.scope = btn.dataset.scope;
    for (const chip of $("scopeBar").querySelectorAll("[data-scope]")) {
      chip.classList.toggle("active", chip.dataset.scope === state.scope);
    }
    refresh(false).catch((err) => setError(err.message));
  });
  const onTagFilter = (e) => {
    const btn = e.target.closest("[data-filter-tag]");
    if (!btn) return;
    state.tag = state.tag === btn.dataset.filterTag ? "" : btn.dataset.filterTag;
    if ($("search").value.trim()) $("search").value = "";
    setView("catalog");
    refresh(false).catch((err) => setError(err.message));
  };
  $("tagFilter").addEventListener("click", onTagFilter);
  $("tagNav").addEventListener("click", onTagFilter);
  $("addTagBtn").addEventListener("click", addTagsFromInput);
  $("tagInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === ",") {
      e.preventDefault();
      addTagsFromInput();
    }
  });
  $("tagEditor").addEventListener("click", (e) => {
    const del = e.target.closest("[data-del-tag]");
    if (del) {
      const removed = state.tags[Number(del.dataset.delTag)];
      state.tags.splice(Number(del.dataset.delTag), 1);
      if (state.tagDraft.selected === removed) state.tagDraft.selected = "";
      renderTagEditor();
      state.dirty = true;
      return;
    }
    const select = e.target.closest("[data-select-tag]");
    if (!select) return;
    const name = select.dataset.selectTag;
    state.tagDraft.selected = state.tagDraft.selected === name ? "" : name;
    const info = tagInfo(name);
    state.tagDraft.color = info.color;
    state.tagDraft.symbol = info.symbol || state.tagDraft.symbol;
    renderTagEditor();
  });
  $("tagStyle").addEventListener("click", (e) => {
    const symbolBtn = e.target.closest("[data-tag-symbol]");
    if (symbolBtn) {
      state.tagDraft.symbol = symbolBtn.dataset.tagSymbol;
      renderTagStyle();
      applyDraftToSelected();
      return;
    }
    const colorBtn = e.target.closest("[data-tag-color]");
    if (!colorBtn) return;
    state.tagDraft.color = colorBtn.dataset.tagColor;
    renderTagStyle();
    applyDraftToSelected();
  });
  $("themeBtn").addEventListener("click", async () => {
    await loadCustomThemes();
    renderThemeList();
    $("themePanel").classList.toggle("hidden");
    if (!$("themePanel").classList.contains("hidden")) loadThemeCatalog();
  });
  $("themeCatalogSearch").addEventListener("input", renderThemeCatalog);
  $("themeCatalog").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-remote-theme]");
    if (!btn) return;
    try {
      await applyRemoteTheme(btn.dataset.remoteTheme, btn.dataset.remoteName);
    } catch (err) {
      setError(err.message);
    }
  });
  $("themeClose").addEventListener("click", () => $("themePanel").classList.add("hidden"));
  $("themeList").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-theme]");
    if (!btn) return;
    const theme = findTheme(btn.dataset.theme);
    if (!theme) return;
    applyTheme(theme);
    renderThemeList();
  });
  $("themeLoadBtn").addEventListener("click", async () => {
    const url = $("themeUrl").value.trim();
    if (!url) return;
    try {
      const theme = await api(`/api/theme?url=${encodeURIComponent(url)}`);
      await api("/api/themes", { method: "POST", body: JSON.stringify(theme) });
      await loadCustomThemes();
      applyTheme(theme);
      renderThemeList();
      toast(`Тема загружена: ${theme.name}`);
    } catch (err) {
      setError(err.message);
    }
  });
  $("themeApplyJson").addEventListener("click", async () => {
    try {
      const parsed = JSON.parse($("themeJson").value);
      const theme = {
        name: parsed.name || "custom",
        colors: parsed.theme_colors || parsed.variables || parsed.colors || parsed,
        source: "paste",
      };
      await api("/api/themes", { method: "POST", body: JSON.stringify(theme) });
      await loadCustomThemes();
      applyTheme(theme);
      renderThemeList();
      toast(`Тема применена: ${theme.name}`);
    } catch (err) {
      setError(err.message || "Некорректный JSON темы");
    }
  });
  $("newSnippetBtn").addEventListener("click", startNew);
  $("closeEditorBtn").addEventListener("click", closeDrawer);
  $("drawerBackdrop").addEventListener("click", closeDrawer);
  bindListClicks($("topList"));
  bindListClicks($("snippetList"));
  bindListClicks($("searchList"));
  $("editorForm").addEventListener("submit", saveCurrent);
  $("editorForm").addEventListener("input", () => {
    state.dirty = true;
  });
  $("kind").addEventListener("change", updateContentLabel);
  $("copyBtn").addEventListener("click", () => {
    const text = $("content").value;
    navigator.clipboard.writeText(text).then(
      () => toast("Текст сниппета скопирован"),
      () => setError("Не удалось скопировать")
    );
  });
  $("deleteBtn").addEventListener("click", () => deleteCurrent().catch((e) => setError(e.message)));
  $("duplicateBtn").addEventListener("click", () => {
    if (!state.selected) return;
    const copy = structuredClone(state.selected);
    copy.all_triggers = (copy.all_triggers || []).map((t) => `${t}-copy`);
    copy.trigger = copy.all_triggers[0];
    showEditor(copy, true);
  });
  $("reloadEspanso").addEventListener("click", async () => {
    try {
      await api("/api/reload", { method: "POST", body: "{}" });
      toast("Espanso перезапущен");
      await refresh(true);
    } catch (err) {
      setError(err.message);
    }
  });
  $("newFileBtn").addEventListener("click", async () => {
    const name = prompt("Имя нового файла, например emails.yml");
    if (!name) return;
    try {
      await api("/api/file", { method: "POST", body: JSON.stringify({ name }) });
      toast("Файл создан");
      await refresh(false);
    } catch (err) {
      setError(err.message);
    }
  });
  document.querySelectorAll("[data-insert]").forEach((btn) => {
    btn.addEventListener("click", () => insertAtCursor(btn.dataset.insert));
  });
  document.querySelectorAll("[data-var]").forEach((btn) => {
    btn.addEventListener("click", () => addVar(btn.dataset.var));
  });
  document.querySelectorAll("[data-add-var]").forEach((btn) => {
    btn.addEventListener("click", () => addVar(btn.dataset.addVar));
  });
  $("varsList").addEventListener("click", (e) => {
    const t = e.target;
    if (t.dataset.delVar != null) {
      collectVarsFromDom();
      state.vars.splice(Number(t.dataset.delVar), 1);
      renderVars();
      state.dirty = true;
    }
    if (t.dataset.addChoice != null) {
      collectVarsFromDom();
      const i = Number(t.dataset.addChoice);
      state.vars[i].params.values = state.vars[i].params.values || [];
      state.vars[i].params.values.push({ label: "Новый вариант", id: "" });
      renderVars();
      state.dirty = true;
    }
    if (t.dataset.delChoice != null) {
      collectVarsFromDom();
      const i = Number(t.dataset.delChoice);
      state.vars[i].params.values.splice(Number(t.dataset.ci), 1);
      renderVars();
      state.dirty = true;
    }
    if (t.dataset.addField != null) {
      collectVarsFromDom();
      const i = Number(t.dataset.addField);
      state.vars[i].params.fields = state.vars[i].params.fields || {};
      let name = "field";
      let n = 1;
      while (state.vars[i].params.fields[name]) {
        n += 1;
        name = `field${n}`;
      }
      state.vars[i].params.fields[name] = null;
      renderVars();
      state.dirty = true;
    }
    if (t.dataset.delField != null) {
      collectVarsFromDom();
      const i = Number(t.dataset.delField);
      const old = t.dataset.name;
      const next = {};
      for (const [k, v] of Object.entries(state.vars[i].params.fields || {})) {
        if (k !== old) next[k] = v;
      }
      state.vars[i].params.fields = next;
      renderVars();
      state.dirty = true;
    }
  });
  $("varsList").addEventListener("change", (e) => {
    const input = e.target;
    if (input.dataset.formName == null) return;
    collectVarsFromDom();
    const i = Number(input.dataset.formName);
    const card = input.closest(".var-card");
    const names = [...card.querySelectorAll("[data-form-name]")].map((el) => el.value.trim()).filter(Boolean);
    const next = {};
    for (const name of names) next[name] = null;
    state.vars[i].params.fields = next;
    renderVars();
    state.dirty = true;
  });

  document.addEventListener("keydown", (e) => {
    const meta = e.metaKey || e.ctrlKey;
    if (e.key === "Escape" && state.editorOpen) {
      e.preventDefault();
      closeDrawer();
    }
    if (meta && e.key.toLowerCase() === "s") {
      e.preventDefault();
      if (!$("editorForm").classList.contains("hidden")) saveCurrent();
    }
    if (meta && e.key.toLowerCase() === "n") {
      e.preventDefault();
      startNew();
    }
    if (meta && e.key.toLowerCase() === "k") {
      e.preventDefault();
      $("search").focus();
    }
    if (e.key === "/" && document.activeElement === document.body) {
      e.preventDefault();
      $("search").focus();
    }
    if ($("search").value.trim() && (e.key === "ArrowDown" || e.key === "ArrowUp" || e.key === "Enter")) {
      const rows = [...$("searchList").querySelectorAll(".snippet-item")];
      if (!rows.length) return;
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        state.searchIndex = e.key === "ArrowDown"
          ? Math.min(state.searchIndex + 1, rows.length - 1)
          : Math.max(state.searchIndex - 1, 0);
        renderSearch();
        rows[state.searchIndex]?.scrollIntoView({ block: "nearest" });
      }
      if (e.key === "Enter" && document.activeElement === $("search")) {
        e.preventDefault();
        const row = rows[state.searchIndex] || rows[0];
        if (row?.dataset.file) copySnippet(row.dataset.file, Number(row.dataset.index)).catch((err) => setError(err.message));
      }
    }
  });
}

bind();
setView("home");
$("search").focus();
refresh(false).catch((err) => {
  $("statusLine").textContent = err.message;
});
