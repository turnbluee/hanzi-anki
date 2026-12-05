import {
  createStarterRows,
  emptyRow,
  parseTableText,
  serializeRowsToTsv,
  slugifyUid,
} from "./tsv.js";

const STORAGE_KEY = "hanzi-anki-studio-draft-v1";
const THEME_KEY = "hanzi-anki-studio-theme";

function generateUuid() {
  if (globalThis.crypto && typeof globalThis.crypto.randomUUID === "function") {
    return globalThis.crypto.randomUUID().toLowerCase();
  }
  return "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === "x" ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

function defaultState() {
  const cid = generateUuid();
  return {
    course_id: cid,
    name: "Мой китайский",
    version: "1.0.0",
    deck_root: `Мой китайский [${cid.slice(0, 8)}]`,
    deck_root_custom: false,
    package_name: "",
    directions: ["writing", "translation"],
    layout: {
      group_subdecks: true,
      group_packages: false,
      package_names: {},
    },
    validation: {
      require_audio: false,
      error_codes: [],
    },
    audio_manifest: "",
    strict: false,
    use_kaiti: false,
    rows: createStarterRows(),
  };
}

function sanitizeRow(raw) {
  const base = emptyRow("");
  if (!raw || typeof raw !== "object") return base;
  for (const key of Object.keys(base)) {
    if (raw[key] !== undefined && raw[key] !== null) {
      base[key] = String(raw[key]);
    }
  }
  if (!base.kind) base.kind = "word";
  return base;
}

function loadDraftState() {
  const fallback = defaultState();
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (!raw) return fallback;
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || !Array.isArray(parsed.rows)) return fallback;
    const cid = typeof parsed.course_id === "string" && parsed.course_id.trim()
      ? parsed.course_id.trim()
      : fallback.course_id;
    const name = typeof parsed.name === "string" ? parsed.name : fallback.name;
    const version = typeof parsed.version === "string" ? parsed.version : fallback.version;
    const deckRoot = typeof parsed.deck_root === "string" && parsed.deck_root.trim()
      ? parsed.deck_root
      : `${name.trim() || "Мой китайский"} [${cid.slice(0, 8)}]`;
    const directions = Array.isArray(parsed.directions)
      ? parsed.directions.filter((d) => d === "writing" || d === "translation")
      : fallback.directions;
    const rawLayout = parsed.layout && typeof parsed.layout === "object" ? parsed.layout : {};
    const rawPkgNames = rawLayout.package_names && typeof rawLayout.package_names === "object" && !Array.isArray(rawLayout.package_names)
      ? rawLayout.package_names
      : {};
    const rawVal = parsed.validation && typeof parsed.validation === "object" ? parsed.validation : {};
    const rows = parsed.rows.filter((r) => r && typeof r === "object").map(sanitizeRow);
    return {
      ...fallback,
      course_id: cid,
      name,
      version,
      deck_root: deckRoot,
      deck_root_custom: Boolean(parsed.deck_root_custom),
      package_name: typeof parsed.package_name === "string" ? parsed.package_name : "",
      directions,
      layout: {
        group_subdecks: rawLayout.group_subdecks !== undefined ? Boolean(rawLayout.group_subdecks) : true,
        group_packages: Boolean(rawLayout.group_packages),
        package_names: { ...rawPkgNames },
      },
      validation: {
        require_audio: Boolean(rawVal.require_audio),
        error_codes: Array.isArray(rawVal.error_codes) ? rawVal.error_codes.map(String) : [],
      },
      audio_manifest: typeof parsed.audio_manifest === "string" ? parsed.audio_manifest : "",
      strict: Boolean(parsed.strict),
      use_kaiti: Boolean(parsed.use_kaiti),
      rows: rows.length ? rows : fallback.rows,
    };
  } catch {
    return fallback;
  }
}

const state = loadDraftState();
// Хранение бинарных файлов в памяти текущей сессии:
const audioStore = new Map(); // key (например "audio/ni.mp3") -> Uint8Array
const audioObjectUrls = new Map(); // key -> blob URL для предпрослушивания
let fontStore = null; // { name: string, bytes: Uint8Array } | null
let builtinKaitiConfig = { path: null, label: "KaiTi" };
let builtinKaitiCache = null; // { name: string, bytes: Uint8Array } | null
let lastDiagnostics = { errorLines: new Set(), warnLines: new Set(), errorUids: new Set(), warnUids: new Set() };
let activeAudioRow = null;
let audioUrlAbortController = null;
let isFetchingAudioUrl = false;
let engineReady = false;
let busy = false;
let saveDraftTimer = null;

// DOM-элементы
const el = {
  engineBadge: document.getElementById("engine-badge"),
  engineStatus: document.getElementById("engine-status-text"),
  courseName: document.getElementById("course-name"),
  courseVersion: document.getElementById("course-version"),
  courseDeckRoot: document.getElementById("course-deck-root"),
  courseId: document.getElementById("course-id"),
  dirWriting: document.getElementById("dir-writing"),
  dirTranslation: document.getElementById("dir-translation"),
  optSubdecks: document.getElementById("opt-group-subdecks"),
  optGroupPkgs: document.getElementById("opt-group-packages"),
  optStrict: document.getElementById("opt-strict"),
  optUseKaiti: document.getElementById("opt-use-kaiti"),
  kaitiCheckboxLabel: document.getElementById("kaiti-checkbox-label"),
  btnNewUuid: document.getElementById("btn-new-uuid"),
  btnPickFont: document.getElementById("btn-pick-font"),
  inputFont: document.getElementById("input-font"),
  fontLabel: document.getElementById("font-label"),
  btnClearFont: document.getElementById("btn-clear-font"),
  cardsCount: document.getElementById("cards-count"),
  cardsTable: document.getElementById("cards-table"),
  cardsTbody: document.getElementById("cards-tbody"),
  toggleAdvanced: document.getElementById("toggle-advanced"),
  btnAddRow: document.getElementById("btn-add-row"),
  btnAddRowBottom: document.getElementById("btn-add-row-bottom"),
  btnPasteModal: document.getElementById("btn-paste-modal"),
  btnUploadTsv: document.getElementById("btn-upload-tsv"),
  inputUploadTsv: document.getElementById("input-upload-tsv"),
  btnDownloadTsv: document.getElementById("btn-download-tsv"),
  btnLoadStarter: document.getElementById("btn-load-starter"),
  btnClearRows: document.getElementById("btn-clear-rows"),
  btnCheck: document.getElementById("btn-check"),
  btnBuild: document.getElementById("btn-build"),
  btnOpenZip: document.getElementById("btn-open-zip"),
  inputOpenZip: document.getElementById("input-open-zip"),
  btnSaveZip: document.getElementById("btn-save-zip"),
  btnTheme: document.getElementById("btn-theme"),
  reportBox: document.getElementById("report-box"),
  pasteDialog: document.getElementById("paste-dialog"),
  pasteTextarea: document.getElementById("paste-textarea"),
  pasteReplace: document.getElementById("paste-replace"),
  btnPasteApply: document.getElementById("btn-paste-apply"),
  audioUrlDialog: document.getElementById("audio-url-dialog"),
  audioUrlInput: document.getElementById("audio-url-input"),
  audioUrlError: document.getElementById("audio-url-error"),
  btnAudioUrlFetch: document.getElementById("btn-audio-url-fetch"),
  rowAudioPicker: document.getElementById("row-audio-picker"),
  audioPreview: document.getElementById("audio-preview"),
  floatingTooltip: document.getElementById("floating-tooltip"),
};

// Тема оформления
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  el.btnTheme.textContent = theme === "dark" ? "☀" : "☾";
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    // ignore
  }
}

(function initTheme() {
  const saved = (() => {
    try {
      return localStorage.getItem(THEME_KEY);
    } catch {
      return null;
    }
  })();
  const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  applyTheme(saved || (prefersDark ? "dark" : "light"));
})();

el.btnTheme.addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme(next);
});

function flushDraft() {
  if (saveDraftTimer !== null) {
    clearTimeout(saveDraftTimer);
    saveDraftTimer = null;
  }
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
  } catch {
    // ignore quota errors
  }
}

function saveDraft(immediate = false) {
  if (immediate) {
    flushDraft();
    return;
  }
  if (saveDraftTimer !== null) clearTimeout(saveDraftTimer);
  saveDraftTimer = setTimeout(flushDraft, 150);
}

window.addEventListener("beforeunload", flushDraft);

function clearDiagnostics() {
  lastDiagnostics = { errorLines: new Set(), warnLines: new Set(), errorUids: new Set(), warnUids: new Set() };
  el.reportBox.hidden = true;
}

function pruneUnusedAudio() {
  const referenced = new Set(state.rows.map((r) => r.audio).filter(Boolean));
  for (const key of Array.from(audioStore.keys())) {
    if (!referenced.has(key)) {
      audioStore.delete(key);
      const url = audioObjectUrls.get(key);
      if (url) {
        if (el.audioPreview.src === url) {
          el.audioPreview.pause();
          el.audioPreview.removeAttribute("src");
        }
        URL.revokeObjectURL(url);
        audioObjectUrls.delete(key);
      }
    }
  }
}

function setEngineStatus(stage, message) {
  if (stage === "ready") {
    el.engineBadge.hidden = true;
    return;
  }
  el.engineBadge.hidden = false;
  el.engineStatus.textContent = message;
  el.engineBadge.className = `badge badge-${stage === "error" ? "error" : "loading"}`;
}

function updateActionButtons() {
  const canRun = engineReady && !busy;
  el.btnCheck.disabled = !canRun;
  el.btnBuild.disabled = !canRun;
  el.btnSaveZip.disabled = !canRun;
  el.btnOpenZip.disabled = !canRun;
}

function syncSettingsToDom() {
  el.courseName.value = state.name;
  el.courseVersion.value = state.version;
  el.courseDeckRoot.value = state.deck_root;
  el.courseId.value = state.course_id;
  el.dirWriting.checked = state.directions.includes("writing");
  el.dirTranslation.checked = state.directions.includes("translation");
  el.optSubdecks.checked = Boolean(state.layout.group_subdecks);
  el.optGroupPkgs.checked = Boolean(state.layout.group_packages);
  el.optStrict.checked = Boolean(state.strict);
  el.optUseKaiti.checked = Boolean(state.use_kaiti && !fontStore);
  el.optUseKaiti.disabled = !builtinKaitiConfig.path;
  if (!builtinKaitiConfig.path) {
    el.kaitiCheckboxLabel.textContent = "Использовать KaiTi (не собран локально)";
  } else {
    el.kaitiCheckboxLabel.textContent = "Использовать KaiTi";
  }
  if (fontStore) {
    el.fontLabel.textContent = `Свой шрифт: ${fontStore.name} (${Math.round(fontStore.bytes.byteLength / 1024)} КБ)`;
    el.fontLabel.hidden = false;
    el.btnClearFont.hidden = false;
  } else {
    el.fontLabel.textContent = "";
    el.fontLabel.hidden = true;
    el.btnClearFont.hidden = true;
  }
}

function buildProjectPayload() {
  const dirs = [];
  if (state.directions.includes("writing")) dirs.push("writing");
  if (state.directions.includes("translation")) dirs.push("translation");

  // Оставляем в audio только прикреплённые в текущей сессии файлы
  const rows = state.rows.map((row) => ({
    ...row,
    audio: row.audio && audioStore.has(row.audio) ? row.audio : "",
  }));

  return {
    course_id: state.course_id,
    name: state.name.trim() || "Мой китайский",
    version: state.version.trim() || "1.0.0",
    deck_root: state.deck_root.trim() || `${state.name.trim() || "Мой китайский"} [${state.course_id.slice(0, 8)}]`,
    package_name: (state.package_name || "").trim(),
    directions: dirs,
    layout: {
      group_subdecks: Boolean(state.layout.group_subdecks),
      group_packages: Boolean(state.layout.group_packages),
      package_names: state.layout.package_names && typeof state.layout.package_names === "object"
        ? { ...state.layout.package_names }
        : {},
    },
    validation: {
      require_audio: Boolean(state.validation && state.validation.require_audio),
      error_codes: Array.isArray(state.validation && state.validation.error_codes)
        ? [...state.validation.error_codes]
        : [],
    },
    audio_manifest: (state.audio_manifest || "").trim(),
    strict: Boolean(state.strict),
    rows,
  };
}

async function resolveActiveFont() {
  if (fontStore) {
    return { name: fontStore.name, bytes: fontStore.bytes };
  }
  if (state.use_kaiti && builtinKaitiConfig.path) {
    if (!builtinKaitiCache) {
      setEngineStatus("loading", "Загружаю встроенный шрифт KaiTi...");
      const res = await fetch(builtinKaitiConfig.path);
      if (!res.ok) {
        throw new Error(`Не удалось загрузить встроенный шрифт KaiTi (${res.status})`);
      }
      const buf = await res.arrayBuffer();
      builtinKaitiCache = { name: "kaiti.woff2", bytes: new Uint8Array(buf) };
    }
    return builtinKaitiCache;
  }
  return null;
}

async function collectWorkerMedia() {
  const audio = [];
  for (const row of state.rows) {
    if (row.audio && audioStore.has(row.audio)) {
      audio.push([row.audio, audioStore.get(row.audio)]);
    }
  }
  const font = await resolveActiveFont();
  return { audio, font };
}

function renderTable() {
  el.cardsCount.textContent = String(state.rows.length);
  const frag = document.createDocumentFragment();

  state.rows.forEach((row, index) => {
    const tsvLine = index + 2;
    const tr = document.createElement("tr");
    tr.dataset.rowIndex = String(index);
    const hasErr =
      lastDiagnostics.errorLines.has(tsvLine) ||
      (row.uid && lastDiagnostics.errorUids.has(row.uid));
    const hasWarn =
      lastDiagnostics.warnLines.has(tsvLine) ||
      (row.uid && lastDiagnostics.warnUids.has(row.uid));
    if (hasErr) tr.classList.add("row-error");
    else if (hasWarn) tr.classList.add("row-warning");

    // #
    const tdNum = document.createElement("td");
    tdNum.className = "col-num";
    tdNum.textContent = String(index + 1);
    tr.appendChild(tdNum);

    const makeInputCell = (field, cls, placeholder, ariaLabel, adv = false) => {
      const td = document.createElement("td");
      if (adv) td.className = "col-adv";
      const input = document.createElement("input");
      input.type = "text";
      input.className = cls;
      input.value = row[field] || "";
      input.placeholder = placeholder;
      input.setAttribute("aria-label", `${ariaLabel} (строка ${index + 1})`);
      input.addEventListener("input", () => {
        row[field] = input.value;
        saveDraft();
      });
      td.appendChild(input);
      return td;
    };

    tr.appendChild(makeInputCell("uid", "input-uid", "card-001", "UID"));
    tr.appendChild(makeInputCell("hanzi", "input-hanzi", "你好", "Иероглиф"));
    tr.appendChild(makeInputCell("pinyin", "input-pinyin", "ni3hao3", "Pinyin"));
    tr.appendChild(makeInputCell("russian", "input-russian", "привет", "Перевод"));
    tr.appendChild(makeInputCell("group", "input-group", "Урок 1", "Урок / группа"));

    // Аудио
    const tdAudio = document.createElement("td");
    tdAudio.className = "col-audio";
    const audioWrap = document.createElement("div");
    audioWrap.className = "audio-cell";
    const hasAudio = Boolean(row.audio && audioStore.has(row.audio));
    if (hasAudio) {
      const chip = document.createElement("span");
      chip.className = "audio-chip";
      const playBtn = document.createElement("button");
      playBtn.type = "button";
      playBtn.className = "icon-mini";
      playBtn.textContent = "▶";
      playBtn.title = "Прослушать";
      playBtn.setAttribute("aria-label", `Прослушать озвучку строки ${index + 1}`);
      playBtn.addEventListener("click", () => playRowAudio(row.audio));

      const nameSpan = document.createElement("span");
      nameSpan.className = "audio-name";
      nameSpan.textContent = row.audio.replace(/^audio\//, "");
      nameSpan.title = row.audio;

      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "icon-mini";
      delBtn.textContent = "×";
      delBtn.title = "Убрать аудио";
      delBtn.setAttribute("aria-label", `Убрать аудио строки ${index + 1}`);
      delBtn.addEventListener("click", () => {
        row.audio = "";
        pruneUnusedAudio();
        saveDraft(true);
        renderTable();
      });
      chip.append(playBtn, nameSpan, delBtn);
      audioWrap.appendChild(chip);
    } else {
      const pickBtn = document.createElement("button");
      pickBtn.type = "button";
      pickBtn.className = "btn btn-secondary btn-sm";
      pickBtn.textContent = "+ MP3";
      pickBtn.title = "Прикрепить локальный MP3-файл";
      pickBtn.addEventListener("click", () => {
        activeAudioRow = row;
        el.rowAudioPicker.value = "";
        el.rowAudioPicker.click();
      });

      const urlBtn = document.createElement("button");
      urlBtn.type = "button";
      urlBtn.className = "btn btn-secondary btn-sm";
      urlBtn.textContent = "URL";
      urlBtn.title = "Загрузить MP3 по прямой ссылке";
      urlBtn.addEventListener("click", () => {
        if (audioUrlAbortController) {
          audioUrlAbortController.abort();
          audioUrlAbortController = null;
        }
        isFetchingAudioUrl = false;
        activeAudioRow = row;
        el.audioUrlInput.value = "";
        el.audioUrlError.hidden = true;
        el.audioUrlError.textContent = "";
        el.btnAudioUrlFetch.disabled = false;
        el.btnAudioUrlFetch.textContent = "Загрузить MP3";
        el.audioUrlDialog.showModal();
        el.audioUrlInput.focus();
      });

      audioWrap.append(pickBtn, urlBtn);
    }
    tdAudio.appendChild(audioWrap);
    tr.appendChild(tdAudio);

    // Расширенные колонки
    const tdKind = document.createElement("td");
    tdKind.className = "col-adv col-kind";
    const selectKind = document.createElement("select");
    selectKind.className = "input-kind";
    selectKind.setAttribute("aria-label", `Тип карточки (строка ${index + 1})`);
    for (const [val, label] of [["word", "слово"], ["radical", "ключ"]]) {
      const opt = document.createElement("option");
      opt.value = val;
      opt.textContent = label;
      if ((row.kind || "word") === val) opt.selected = true;
      selectKind.appendChild(opt);
    }
    selectKind.addEventListener("change", () => {
      row.kind = selectKind.value;
      saveDraft(true);
    });
    tdKind.appendChild(selectKind);
    tr.appendChild(tdKind);

    tr.appendChild(makeInputCell("writing_target", "input-writing-target", "авто (или -)", "Что прописывать", true));
    tr.appendChild(makeInputCell("pinyin_accepted", "input-pinyin-acc", "shui2", "Доп. pinyin", true));
    tr.appendChild(makeInputCell("russian_accepted", "input-russian-acc", "синоним1|синоним2", "Синонимы", true));
    tr.appendChild(makeInputCell("context", "input-context", "уточнение", "Контекст", true));
    tr.appendChild(makeInputCell("notes", "input-notes", "пояснение на обороте", "Заметки", true));

    // Действия строки
    const tdAct = document.createElement("td");
    tdAct.className = "col-actions";
    const dupBtn = document.createElement("button");
    dupBtn.type = "button";
    dupBtn.className = "icon-mini";
    dupBtn.textContent = "⧉";
    dupBtn.title = "Дублировать строку";
    dupBtn.setAttribute("aria-label", `Дублировать строку ${index + 1}`);
    dupBtn.addEventListener("click", () => {
      const used = new Set(state.rows.map((r) => r.uid).filter(Boolean));
      const copy = { ...row, uid: slugifyUid(row.pinyin || row.uid, state.rows.length + 1, used) };
      state.rows.splice(index + 1, 0, copy);
      clearDiagnostics();
      saveDraft(true);
      renderTable();
    });

    const delRowBtn = document.createElement("button");
    delRowBtn.type = "button";
    delRowBtn.className = "icon-mini danger-text";
    delRowBtn.textContent = "✕";
    delRowBtn.title = "Удалить строку";
    delRowBtn.setAttribute("aria-label", `Удалить строку ${index + 1}`);
    delRowBtn.addEventListener("click", () => {
      state.rows.splice(index, 1);
      pruneUnusedAudio();
      clearDiagnostics();
      saveDraft(true);
      renderTable();
    });
    tdAct.append(dupBtn, delRowBtn);
    tr.appendChild(tdAct);

    frag.appendChild(tr);
  });

  el.cardsTbody.replaceChildren(frag);
}

function playRowAudio(key) {
  const bytes = audioStore.get(key);
  if (!bytes) return;
  let url = audioObjectUrls.get(key);
  if (!url) {
    url = URL.createObjectURL(new Blob([bytes], { type: "audio/mpeg" }));
    audioObjectUrls.set(key, url);
  }
  el.audioPreview.src = url;
  el.audioPreview.play().catch(() => {});
}

function downloadBlob(buffer, filename, mime = "application/octet-stream") {
  const blob = new Blob([buffer], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

function focusRowByDiag(diag) {
  let targetIdx = -1;
  if (diag.uid) {
    targetIdx = state.rows.findIndex((r) => r.uid === diag.uid);
  }
  if (targetIdx < 0 && typeof diag.line === "number" && diag.line >= 2) {
    targetIdx = diag.line - 2;
  }
  if (targetIdx < 0) return;
  const tr = el.cardsTbody.querySelector(`tr[data-row-index="${targetIdx}"]`);
  if (tr) {
    tr.scrollIntoView({ behavior: "smooth", block: "center" });
    const firstInput = tr.querySelector("input");
    if (firstInput) firstInput.focus();
  }
}

function renderReport(report, extraSuccessText = "") {
  lastDiagnostics = {
    errorLines: new Set(),
    warnLines: new Set(),
    errorUids: new Set(),
    warnUids: new Set(),
  };

  for (const item of report.errors || []) {
    if (item.line) lastDiagnostics.errorLines.add(item.line);
    if (item.uid) lastDiagnostics.errorUids.add(item.uid);
  }
  for (const item of report.warnings || []) {
    if (item.line) lastDiagnostics.warnLines.add(item.line);
    if (item.uid) lastDiagnostics.warnUids.add(item.uid);
  }
  renderTable();

  el.reportBox.hidden = false;
  el.reportBox.className = "report-box";
  if (!report.ok) {
    el.reportBox.classList.add("report-error");
  } else if ((report.warnings || []).length > 0) {
    el.reportBox.classList.add("report-warn");
  } else {
    el.reportBox.classList.add("report-ok");
  }

  const title = document.createElement("p");
  title.className = "report-title";
  if (extraSuccessText) {
    title.textContent = extraSuccessText;
  } else if (report.ok) {
    const warnCount = (report.warnings || []).length;
    title.textContent =
      warnCount === 0
        ? `Проверка пройдена: ${report.summary.records} карточек, ошибок и замечаний нет.`
        : `Проверка пройдена с замечаниями: ${report.summary.records} карточек, замечаний — ${warnCount}.`;
  } else {
    title.textContent = `Найдены ошибки (${(report.errors || []).length}). Исправьте выделенные строки:`;
  }

  el.reportBox.replaceChildren(title);

  const appendItems = (items, prefix) => {
    if (!items || !items.length) return;
    const ul = document.createElement("ul");
    ul.className = "report-list";
    for (const item of items) {
      const li = document.createElement("li");
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "report-jump";
      const where = item.uid
        ? ` [${item.uid}]`
        : item.line === 1
          ? " (заголовок)"
          : item.line
            ? ` (строка ${item.line - 1})`
            : "";
      btn.textContent = `${prefix}${where}: ${item.message}`;
      btn.addEventListener("click", () => focusRowByDiag(item));
      li.appendChild(btn);
      ul.appendChild(li);
    }
    el.reportBox.appendChild(ul);
  };

  appendItems(report.errors, "Ошибка");
  appendItems(report.warnings, "Замечание");
}

function renderSimpleError(message) {
  el.reportBox.hidden = false;
  el.reportBox.className = "report-box report-error";
  const p = document.createElement("p");
  p.className = "report-title";
  p.textContent = `Ошибка: ${message}`;
  el.reportBox.replaceChildren(p);
}

// Связь с Web Worker (Pyodide)
const worker = new Worker("worker.js");
const pendingRequests = new Map();
let reqSeq = 1;

worker.onmessage = (event) => {
  const msg = event.data;
  if (msg.type === "status") {
    setEngineStatus(msg.stage, msg.message);
    return;
  }
  const handler = pendingRequests.get(msg.id);
  if (!handler) return;
  pendingRequests.delete(msg.id);
  if (msg.ok) handler.resolve(msg.result);
  else handler.reject(new Error(msg.error || "Неизвестная ошибка движка"));
};

function failAllPendingRequests(message) {
  for (const handler of pendingRequests.values()) {
    handler.reject(new Error(message));
  }
  pendingRequests.clear();
  busy = false;
  engineReady = false;
  updateActionButtons();
}

worker.onerror = (err) => {
  const message = `Сбой воркера: ${(err && err.message) || "ошибка загрузки"}`;
  setEngineStatus("error", message);
  failAllPendingRequests(message);
};

worker.onmessageerror = () => {
  const message = "Сбой обмена данными с Python-воркером";
  setEngineStatus("error", message);
  failAllPendingRequests(message);
};

function callWorker(action, payload) {
  return new Promise((resolve, reject) => {
    const id = reqSeq++;
    pendingRequests.set(id, { resolve, reject });
    worker.postMessage({ id, action, payload });
  });
}

async function bootEngine() {
  try {
    const cfgRes = await fetch("app-config.json", { cache: "no-cache" });
    if (!cfgRes.ok) {
      throw new Error("Не найден app-config.json (соберите студию через scripts/build_studio.py)");
    }
    const config = await cfgRes.json();
    builtinKaitiConfig = {
      path: config.builtinKaitiPath || null,
      label: config.builtinKaitiLabel || "KaiTi",
    };
    syncSettingsToDom();
    config.baseUrl = window.location.href;
    await callWorker("init", config);
    engineReady = true;
    updateActionButtons();
  } catch (err) {
    setEngineStatus("error", "Не удалось загрузить Python-движок");
    renderSimpleError(err.message);
  }
}

// Обработчики настроек
el.courseName.addEventListener("input", () => {
  state.name = el.courseName.value;
  if (!state.deck_root_custom) {
    state.deck_root = `${state.name.trim() || "Мой китайский"} [${state.course_id.slice(0, 8)}]`;
    el.courseDeckRoot.value = state.deck_root;
  }
  saveDraft();
});

el.courseVersion.addEventListener("input", () => {
  state.version = el.courseVersion.value;
  saveDraft();
});

el.courseDeckRoot.addEventListener("input", () => {
  state.deck_root = el.courseDeckRoot.value;
  state.deck_root_custom = true;
  saveDraft();
});

el.btnNewUuid.addEventListener("click", () => {
  if (!confirm("Сгенерировать новый ID курса? Это создаст в Anki отдельную независимую колоду.")) return;
  state.course_id = generateUuid();
  if (!state.deck_root_custom) {
    state.deck_root = `${state.name.trim() || "Мой китайский"} [${state.course_id.slice(0, 8)}]`;
  }
  syncSettingsToDom();
  saveDraft();
});

function updateDirections() {
  const dirs = [];
  if (el.dirWriting.checked) dirs.push("writing");
  if (el.dirTranslation.checked) dirs.push("translation");
  state.directions = dirs;
  saveDraft();
}

el.dirWriting.addEventListener("change", updateDirections);
el.dirTranslation.addEventListener("change", updateDirections);
el.optSubdecks.addEventListener("change", () => {
  state.layout.group_subdecks = el.optSubdecks.checked;
  saveDraft();
});
el.optGroupPkgs.addEventListener("change", () => {
  state.layout.group_packages = el.optGroupPkgs.checked;
  saveDraft();
});
el.optStrict.addEventListener("change", () => {
  state.strict = el.optStrict.checked;
  saveDraft();
});

el.optUseKaiti.addEventListener("change", () => {
  state.use_kaiti = el.optUseKaiti.checked;
  if (state.use_kaiti) {
    fontStore = null;
  }
  syncSettingsToDom();
  saveDraft();
});

el.btnPickFont.addEventListener("click", () => {
  el.inputFont.value = "";
  el.inputFont.click();
});

el.inputFont.addEventListener("change", async () => {
  const file = el.inputFont.files && el.inputFont.files[0];
  if (!file) return;
  if (file.size === 0) {
    renderSimpleError("Выбранный файл шрифта пуст (0 байт).");
    return;
  }
  try {
    const buf = await file.arrayBuffer();
    fontStore = { name: file.name, bytes: new Uint8Array(buf) };
    state.use_kaiti = false;
    syncSettingsToDom();
    saveDraft(true);
  } catch (err) {
    renderSimpleError(`Не удалось прочитать файл шрифта: ${err.message || err}`);
  }
});

el.btnClearFont.addEventListener("click", () => {
  fontStore = null;
  syncSettingsToDom();
  saveDraft();
});

// Обработчики таблицы
el.toggleAdvanced.addEventListener("change", () => {
  el.cardsTable.classList.toggle("show-advanced", el.toggleAdvanced.checked);
});

function addEmptyRow() {
  const used = new Set(state.rows.map((r) => r.uid).filter(Boolean));
  const nextUid = slugifyUid("", state.rows.length + 1, used);
  const lastGroup = state.rows.length ? state.rows[state.rows.length - 1].group : "";
  state.rows.push({ ...emptyRow(nextUid), group: lastGroup });
  saveDraft();
  renderTable();
  const lastTr = el.cardsTbody.lastElementChild;
  if (lastTr) {
    const hanziInput = lastTr.querySelector(".input-hanzi");
    if (hanziInput) hanziInput.focus();
  }
}

el.btnAddRow.addEventListener("click", addEmptyRow);
el.btnAddRowBottom.addEventListener("click", addEmptyRow);

function uniqueAudioKey(targetRow, rawName) {
  const baseName = String(rawName || "").replace(/\\/g, "/").split("/").pop() || "";
  const withoutExt = baseName.replace(/\.mp3$/i, "");
  const cleanStem = withoutExt.replace(/[^A-Za-z0-9._-]+/g, "_").replace(/^[._]+|[._]+$/g, "");
  const uidStem = String((targetRow && targetRow.uid) || "")
    .replace(/[^A-Za-z0-9._-]+/g, "_")
    .replace(/^[._]+|[._]+$/g, "");
  const stem = cleanStem || uidStem || "clip";
  const taken = new Set(
    Array.from(audioStore.keys())
      .filter((k) => k !== (targetRow && targetRow.audio))
      .map((k) => k.toLowerCase())
  );
  let candidate = `audio/${stem}.mp3`;
  let counter = 2;
  while (taken.has(candidate.toLowerCase())) {
    candidate = `audio/${stem}-${counter}.mp3`;
    counter += 1;
  }
  return candidate;
}

function attachAudioBytes(targetRow, rawName, bytes) {
  if (!targetRow || !state.rows.includes(targetRow)) return;
  const key = uniqueAudioKey(targetRow, rawName);
  audioStore.set(key, bytes);
  if (audioObjectUrls.has(key)) {
    URL.revokeObjectURL(audioObjectUrls.get(key));
    audioObjectUrls.delete(key);
  }
  targetRow.audio = key;
  pruneUnusedAudio();
  saveDraft(true);
  renderTable();
}

el.rowAudioPicker.addEventListener("change", async () => {
  const targetRow = activeAudioRow;
  const file = el.rowAudioPicker.files && el.rowAudioPicker.files[0];
  if (!file || !targetRow || !state.rows.includes(targetRow)) return;
  if (file.size === 0) {
    renderSimpleError("Выбранный MP3-файл пуст (0 байт).");
    return;
  }
  try {
    const buf = await file.arrayBuffer();
    attachAudioBytes(targetRow, file.name, new Uint8Array(buf));
  } catch (err) {
    renderSimpleError(`Не удалось прочитать MP3-файл: ${err.message || err}`);
  }
});

function showAudioUrlError(message, fallbackUrl = "") {
  el.audioUrlError.hidden = false;
  el.audioUrlError.textContent = message;
  if (fallbackUrl) {
    el.audioUrlError.appendChild(document.createTextNode(" "));
    const link = document.createElement("a");
    link.href = fallbackUrl;
    link.target = "_blank";
    link.rel = "noopener";
    link.textContent = "Открыть ссылку в новой вкладке";
    el.audioUrlError.appendChild(link);
  }
}

function looksLikeMp3Bytes(bytes) {
  if (bytes.byteLength < 4) return false;
  // ID3v2 header ("ID3")
  if (bytes[0] === 0x49 && bytes[1] === 0x44 && bytes[2] === 0x33) return true;
  // MPEG audio frame sync (11 set bits: 0xFF 0xE0..0xFF, valid layer != 00)
  if (bytes[0] === 0xff && (bytes[1] & 0xe0) === 0xe0 && (bytes[1] & 0x06) !== 0x00) return true;
  return false;
}

el.audioUrlDialog.addEventListener("close", () => {
  if (audioUrlAbortController) {
    audioUrlAbortController.abort();
    audioUrlAbortController = null;
  }
  isFetchingAudioUrl = false;
  el.btnAudioUrlFetch.disabled = false;
  el.btnAudioUrlFetch.textContent = "Загрузить MP3";
});

async function fetchAudioFromUrl() {
  if (isFetchingAudioUrl) return;
  const targetRow = activeAudioRow;
  if (!targetRow || !state.rows.includes(targetRow)) {
    el.audioUrlDialog.close();
    return;
  }
  const rawUrl = el.audioUrlInput.value.trim();
  el.audioUrlError.hidden = true;
  if (!rawUrl) {
    showAudioUrlError("Вставьте ссылку на MP3-файл.");
    return;
  }
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    showAudioUrlError("Некорректный формат ссылки. Ожидается полный адрес вида https://...");
    return;
  }
  if (parsed.protocol !== "https:" && parsed.protocol !== "http:") {
    showAudioUrlError("Поддерживаются только ссылки http:// и https://.");
    return;
  }

  const controller = new AbortController();
  audioUrlAbortController = controller;
  isFetchingAudioUrl = true;
  el.btnAudioUrlFetch.disabled = true;
  el.btnAudioUrlFetch.textContent = "Загружаю...";
  try {
    const res = await fetch(parsed.href, { mode: "cors", signal: controller.signal });
    if (controller.signal.aborted) return;
    if (!res.ok) {
      showAudioUrlError(
        `Сервер вернул ошибку ${res.status}. Попробуйте скачать файл вручную и прикрепить кнопкой «+ MP3».`,
        parsed.href
      );
      return;
    }
    const contentType = (res.headers.get("content-type") || "").toLowerCase();
    if (contentType.includes("text/html")) {
      showAudioUrlError(
        "По этой ссылке открывается HTML-страница, а не прямой MP3-файл.",
        parsed.href
      );
      return;
    }
    if (
      contentType.startsWith("text/") ||
      contentType.includes("application/json") ||
      contentType.includes("xml") ||
      contentType.startsWith("image/")
    ) {
      showAudioUrlError(
        `По ссылке вернулся ответ типа ${contentType.split(";")[0]}, а не MP3-аудио.`,
        parsed.href
      );
      return;
    }
    const contentLength = Number(res.headers.get("content-length") || "0");
    if (Number.isFinite(contentLength) && contentLength > 10 * 1024 * 1024) {
      showAudioUrlError("Файл больше 10 МБ — для карточки Anki используйте более короткий MP3.");
      return;
    }
    const buf = await res.arrayBuffer();
    if (controller.signal.aborted) return;
    const bytes = new Uint8Array(buf);
    if (bytes.byteLength < 128) {
      showAudioUrlError("Файл слишком маленький и не похож на MP3.");
      return;
    }
    if (bytes.byteLength > 10 * 1024 * 1024) {
      showAudioUrlError("Файл больше 10 МБ — для карточки Anki используйте более короткий MP3.");
      return;
    }
    const head = new TextDecoder("ascii", { fatal: false }).decode(bytes.slice(0, 64)).trimStart().toLowerCase();
    if (head.startsWith("<!doctype") || head.startsWith("<html") || head.startsWith("<?xml") || head.startsWith("{")) {
      showAudioUrlError("По ссылке вернулась веб-страница или JSON вместо MP3-файла.", parsed.href);
      return;
    }
    if (!contentType.startsWith("audio/") && !looksLikeMp3Bytes(bytes)) {
      showAudioUrlError("Содержимое по ссылке не распознано как MP3-файл.", parsed.href);
      return;
    }
    let urlBasename = "";
    try {
      urlBasename = decodeURIComponent(parsed.pathname.split("/").pop() || "").trim();
    } catch {
      urlBasename = (parsed.pathname.split("/").pop() || "").trim();
    }
    const fallbackStem = (targetRow && targetRow.uid) || "clip";
    attachAudioBytes(targetRow, urlBasename || `${fallbackStem}.mp3`, bytes);
    el.audioUrlDialog.close();
  } catch (err) {
    if (err && err.name === "AbortError") return;
    showAudioUrlError(
      "Браузер не смог скачать файл напрямую: сайт не разрешает загрузку со сторонних страниц (ограничение CORS — так часто бывает на Forvo). Сохраните MP3 вручную и прикрепите кнопкой «+ MP3».",
      parsed.href
    );
  } finally {
    if (audioUrlAbortController === controller) {
      audioUrlAbortController = null;
      isFetchingAudioUrl = false;
      el.btnAudioUrlFetch.disabled = false;
      el.btnAudioUrlFetch.textContent = "Загрузить MP3";
    }
  }
}

el.btnAudioUrlFetch.addEventListener("click", fetchAudioFromUrl);
el.audioUrlInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter") {
    event.preventDefault();
    fetchAudioFromUrl();
  }
});

el.btnPasteModal.addEventListener("click", () => {
  el.pasteTextarea.value = "";
  el.pasteDialog.showModal();
  el.pasteTextarea.focus();
});

el.btnPasteApply.addEventListener("click", () => {
  const existing = el.pasteReplace.checked ? [] : state.rows.map((r) => r.uid);
  const parsed = parseTableText(el.pasteTextarea.value, existing);
  if (!parsed.length) {
    alert("Не удалось распознать строки. Вставьте хотя бы одну строку с иероглифом, пиньинем и переводом.");
    return;
  }
  if (el.pasteReplace.checked) {
    state.rows = parsed;
    pruneUnusedAudio();
  } else {
    state.rows.push(...parsed);
  }
  clearDiagnostics();
  saveDraft(true);
  renderTable();
  el.pasteDialog.close();
});

el.btnUploadTsv.addEventListener("click", () => {
  el.inputUploadTsv.value = "";
  el.inputUploadTsv.click();
});

el.inputUploadTsv.addEventListener("change", async () => {
  const file = el.inputUploadTsv.files && el.inputUploadTsv.files[0];
  if (!file) return;
  try {
    const text = await file.text();
    const parsed = parseTableText(text, []);
    if (!parsed.length) {
      renderSimpleError("Файл пуст или не содержит распознаваемых строк.");
      return;
    }
    if (state.rows.length && !confirm(`Заменить текущую таблицу (${state.rows.length} строк) строками из ${file.name} (${parsed.length} строк)?`)) {
      return;
    }
    state.rows = parsed;
    pruneUnusedAudio();
    clearDiagnostics();
    saveDraft(true);
    renderTable();
  } catch (err) {
    renderSimpleError(`Не удалось прочитать файл таблицы: ${err.message || err}`);
  }
});

el.btnDownloadTsv.addEventListener("click", () => {
  const exportRows = state.rows.map((row) => ({
    ...row,
    audio: row.audio && audioStore.has(row.audio) ? row.audio : "",
  }));
  const tsv = serializeRowsToTsv(exportRows);
  downloadBlob(new TextEncoder().encode(tsv), "cards.tsv", "text/tab-separated-values;charset=utf-8");
});

el.btnLoadStarter.addEventListener("click", () => {
  if (state.rows.length && !confirm("Заменить текущую таблицу стартовым примером из 6 карточек?")) return;
  state.rows = createStarterRows();
  pruneUnusedAudio();
  clearDiagnostics();
  saveDraft(true);
  renderTable();
});

el.btnClearRows.addEventListener("click", () => {
  if (state.rows.length && !confirm("Очистить все строки таблицы?")) return;
  state.rows = [emptyRow("card-001")];
  pruneUnusedAudio();
  clearDiagnostics();
  saveDraft(true);
  renderTable();
});

// Проверка, сборка, сохранение и открытие ZIP
async function runWithBusy(label, fn) {
  busy = true;
  updateActionButtons();
  setEngineStatus("loading", label);
  try {
    return await fn();
  } finally {
    busy = false;
    setEngineStatus("ready", "Движок hanzi-anki готов");
    updateActionButtons();
  }
}

el.btnCheck.addEventListener("click", async () => {
  try {
    const report = await runWithBusy("Проверяю курс...", async () => {
      const projectJson = JSON.stringify(buildProjectPayload());
      const { audio, font } = await collectWorkerMedia();
      return callWorker("check", { projectJson, audio, font });
    });
    renderReport(report);
  } catch (err) {
    renderSimpleError(err.message);
  }
});

el.btnBuild.addEventListener("click", async () => {
  try {
    await runWithBusy("Проверяю и собираю .apkg...", async () => {
      const projectJson = JSON.stringify(buildProjectPayload());
      const { audio, font } = await collectWorkerMedia();
      const report = await callWorker("check", { projectJson, audio, font });
      if (!report.ok) {
        renderReport(report);
        return;
      }
      const { meta, buffer } = await callWorker("build", { projectJson, audio, font });
      downloadBlob(buffer, meta.filename);
      const kb = Math.max(1, Math.round(meta.size / 1024));
      renderReport(
        report,
        `Готово! Скачан файл ${meta.filename} (${kb} КБ, пакетов: ${meta.packages.length}). Откройте его в Anki.`
      );
    });
  } catch (err) {
    renderSimpleError(err.message);
  }
});

el.btnSaveZip.addEventListener("click", async () => {
  try {
    await runWithBusy("Упаковываю проект .zip...", async () => {
      const projectJson = JSON.stringify(buildProjectPayload());
      const { audio, font } = await collectWorkerMedia();
      const { meta, buffer } = await callWorker("exportZip", { projectJson, audio, font });
      downloadBlob(buffer, meta.filename, "application/zip");
    });
  } catch (err) {
    renderSimpleError(err.message);
  }
});

el.btnOpenZip.addEventListener("click", () => {
  el.inputOpenZip.value = "";
  el.inputOpenZip.click();
});

el.inputOpenZip.addEventListener("change", async () => {
  const file = el.inputOpenZip.files && el.inputOpenZip.files[0];
  if (!file) return;
  try {
    await runWithBusy("Открываю проект .zip...", async () => {
      const bytes = new Uint8Array(await file.arrayBuffer());
      const { project, audio, font } = await callWorker("importZip", { bytes });
      audioStore.clear();
      for (const url of audioObjectUrls.values()) URL.revokeObjectURL(url);
      audioObjectUrls.clear();
      for (const [key, buf] of audio) {
        audioStore.set(key, new Uint8Array(buf));
      }
      fontStore = font ? { name: font.name, bytes: new Uint8Array(font.buffer) } : null;
      state.use_kaiti = false;
      Object.assign(state, {
        course_id: project.course_id,
        name: project.name,
        version: project.version,
        deck_root: project.deck_root || `${project.name} [${project.course_id.slice(0, 8)}]`,
        deck_root_custom: true,
        package_name: project.package_name || "",
        directions: Array.isArray(project.directions) ? project.directions : ["writing", "translation"],
        layout: {
          group_subdecks: project.layout ? Boolean(project.layout.group_subdecks) : true,
          group_packages: project.layout ? Boolean(project.layout.group_packages) : false,
          package_names: project.layout && project.layout.package_names && typeof project.layout.package_names === "object"
            ? { ...project.layout.package_names }
            : {},
        },
        validation: {
          require_audio: project.validation ? Boolean(project.validation.require_audio) : false,
          error_codes: project.validation && Array.isArray(project.validation.error_codes)
            ? [...project.validation.error_codes]
            : [],
        },
        audio_manifest: project.audio_manifest || "",
        strict: Boolean(project.strict),
        rows: project.rows.length ? project.rows.map(sanitizeRow) : [emptyRow("card-001")],
      });
      lastDiagnostics = { errorLines: new Set(), warnLines: new Set(), errorUids: new Set(), warnUids: new Set() };
      saveDraft(true);
      syncSettingsToDom();
      renderTable();
      el.reportBox.hidden = false;
      el.reportBox.className = "report-box report-ok";
      el.reportBox.textContent = `Проект «${state.name}» v${state.version} открыт (${state.rows.length} карточек, аудио: ${audioStore.size}).`;
    });
  } catch (err) {
    renderSimpleError(err.message);
  }
});

// Всплывающие подсказки для кнопок "?" (работают по наведению, фокусу и клику/тапу, не обрезаются таблицей)
let tooltipAnchor = null;
let tooltipPinned = false;

function positionTooltip(anchor) {
  const rect = anchor.getBoundingClientRect();
  const tipRect = el.floatingTooltip.getBoundingClientRect();
  const maxLeft = Math.max(8, window.innerWidth - tipRect.width - 8);
  const left = Math.max(8, Math.min(rect.left + rect.width / 2 - tipRect.width / 2, maxLeft));
  const top = rect.bottom + 8 + tipRect.height <= window.innerHeight
    ? rect.bottom + 8
    : Math.max(8, rect.top - tipRect.height - 8);
  el.floatingTooltip.style.left = `${Math.round(left)}px`;
  el.floatingTooltip.style.top = `${Math.round(top)}px`;
}

function showTooltip(anchor, { pin = false } = {}) {
  const text = anchor.getAttribute("data-tooltip");
  if (!text) return;
  if (tooltipAnchor && tooltipAnchor !== anchor) {
    tooltipAnchor.removeAttribute("aria-describedby");
  }
  tooltipAnchor = anchor;
  if (pin) tooltipPinned = true;
  anchor.setAttribute("aria-describedby", "floating-tooltip");
  el.floatingTooltip.textContent = text;
  el.floatingTooltip.hidden = false;
  positionTooltip(anchor);
}

function hideTooltip() {
  if (tooltipAnchor) {
    tooltipAnchor.removeAttribute("aria-describedby");
  }
  tooltipAnchor = null;
  tooltipPinned = false;
  el.floatingTooltip.hidden = true;
}

for (const trigger of document.querySelectorAll("[data-tooltip]")) {
  trigger.addEventListener("mouseenter", () => {
    if (!tooltipPinned) showTooltip(trigger);
  });
  trigger.addEventListener("focus", () => {
    if (!tooltipPinned) showTooltip(trigger);
  });
  trigger.addEventListener("mouseleave", () => {
    if (tooltipAnchor === trigger && !tooltipPinned) hideTooltip();
  });
  trigger.addEventListener("blur", () => {
    if (tooltipAnchor === trigger && !tooltipPinned) hideTooltip();
  });
  trigger.addEventListener("click", (event) => {
    event.stopPropagation();
    if (tooltipAnchor === trigger && tooltipPinned) {
      hideTooltip();
    } else {
      showTooltip(trigger, { pin: true });
    }
  });
}

document.addEventListener("click", (event) => {
  if (tooltipAnchor && !tooltipAnchor.contains(event.target)) {
    hideTooltip();
  }
});
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && tooltipAnchor) {
    hideTooltip();
  }
});
window.addEventListener("scroll", hideTooltip, true);
window.addEventListener("resize", () => {
  if (tooltipAnchor && !el.floatingTooltip.hidden) {
    positionTooltip(tooltipAnchor);
  }
});

// Инициализация UI и запуск Pyodide в фоне
syncSettingsToDom();
renderTable();
updateActionButtons();
bootEngine();
