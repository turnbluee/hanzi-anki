// Парсинг и сериализация таблиц карточек (TSV / CSV / вставка из Excel и Google Sheets).

export const STUDIO_COLUMNS = [
  "uid",
  "hanzi",
  "pinyin",
  "russian",
  "kind",
  "writing_target",
  "pinyin_accepted",
  "russian_accepted",
  "context",
  "notes",
  "group",
  "audio",
];

const HEADER_ALIASES = Object.assign(Object.create(null), {
  uid: "uid",
  id: "uid",
  код: "uid",
  hanzi: "hanzi",
  character: "hanzi",
  characters: "hanzi",
  иероглиф: "hanzi",
  иероглифы: "hanzi",
  китайский: "hanzi",
  слово: "hanzi",
  pinyin: "pinyin",
  пиньинь: "pinyin",
  чтение: "pinyin",
  russian: "russian",
  translation: "russian",
  meaning: "russian",
  перевод: "russian",
  значение: "russian",
  русский: "russian",
  kind: "kind",
  type: "kind",
  тип: "kind",
  writing_target: "writing_target",
  writing: "writing_target",
  пропись: "writing_target",
  "цель письма": "writing_target",
  "что прописывать": "writing_target",
  pinyin_accepted: "pinyin_accepted",
  "доп. пиньинь": "pinyin_accepted",
  "доп пиньинь": "pinyin_accepted",
  "доп. pinyin": "pinyin_accepted",
  "доп pinyin": "pinyin_accepted",
  russian_accepted: "russian_accepted",
  synonyms: "russian_accepted",
  синонимы: "russian_accepted",
  "синонимы (через |)": "russian_accepted",
  "доп. переводы": "russian_accepted",
  "доп переводы": "russian_accepted",
  context: "context",
  контекст: "context",
  уточнение: "context",
  notes: "notes",
  note: "notes",
  заметки: "notes",
  пояснение: "notes",
  пример: "notes",
  group: "group",
  lesson: "group",
  deck: "group",
  группа: "group",
  урок: "group",
  "урок / группа": "group",
  "урок/группа": "group",
  тема: "group",
  раздел: "group",
  audio: "audio",
  sound: "audio",
  аудио: "audio",
  озвучка: "audio",
  "озвучка mp3": "audio",
});

const KIND_ALIASES = Object.assign(Object.create(null), {
  word: "word",
  слово: "word",
  radical: "radical",
  ключ: "radical",
});

const CJK_RE = /[\u3007\u2e80-\u2e99\u2e9b-\u2ef3\u2f00-\u2fd5\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]|[\u{20000}-\u{2ee5f}]|[\u{2f800}-\u{2fa1f}]|[\u{30000}-\u{323af}]/u;

function normalizeHeaderName(col) {
  return String(col || "")
    .trim()
    .replace(/\s*\*\s*$/, "")
    .replace(/\s+/g, " ")
    .toLowerCase();
}

export function emptyRow(uid = "") {
  return {
    uid,
    hanzi: "",
    pinyin: "",
    russian: "",
    kind: "word",
    writing_target: "",
    pinyin_accepted: "",
    russian_accepted: "",
    context: "",
    notes: "",
    group: "",
    audio: "",
  };
}

export function slugifyUid(pinyin, fallbackIndex, usedUids) {
  const cleaned = String(pinyin || "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
  const base = cleaned || `card-${String(fallbackIndex).padStart(3, "0")}`;
  let candidate = base;
  let suffix = 2;
  while (usedUids.has(candidate)) {
    candidate = `${base}-${suffix}`;
    suffix += 1;
  }
  usedUids.add(candidate);
  return candidate;
}

function detectDelimiter(text) {
  const firstLine = text.split(/\r?\n/).find((line) => line.trim().length > 0) || "";
  // Считаем разделители вне кавычек, чтобы таб или запятая внутри "..." не сбивали формат.
  const unquoted = firstLine.replace(/"(?:[^"]|"")*"/g, "");
  if (unquoted.includes("\t")) return "\t";
  const semicolons = (unquoted.match(/;/g) || []).length;
  const commas = (unquoted.match(/,/g) || []).length;
  return semicolons > commas ? ";" : ",";
}

function isPlainUniformTsv(text) {
  // Если каждая непустая строка имеет ту же ширину по \t, что и первая строка,
  // то перед нами обычный cards.tsv (QUOTE_NONE без многострочных кавычек Excel).
  const lines = text.split(/\r?\n/).filter((line) => line.trim().length > 0);
  if (!lines.length) return true;
  const width = lines[0].split("\t").length;
  return width >= 2 && lines.every((line) => line.split("\t").length === width);
}

function parsePlainTsv(text) {
  return text
    .split(/\r?\n/)
    .map((line) => line.split("\t").map((cell) => cell.trim()))
    .filter((row) => row.some((item) => item.length > 0));
}

function isQuotedTsvCell(text, startIdx) {
  // В Excel/Google Sheets многострочные ячейки в TSV обрамляются кавычками по RFC 4180.
  for (let j = startIdx + 1; j < text.length; j += 1) {
    if (text[j] === '"') {
      if (text[j + 1] === '"') {
        j += 1;
        continue;
      }
      const next = text[j + 1];
      return next === undefined || next === "\t" || next === "\r" || next === "\n";
    }
  }
  return false;
}

function parseDelimited(text, delimiter) {
  if (delimiter === "\t" && isPlainUniformTsv(text)) {
    return parsePlainTsv(text);
  }
  const rows = [];
  let row = [];
  let cell = "";
  let inQuotes = false;

  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (inQuotes) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          cell += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        cell += ch;
      }
      continue;
    }
    if (
      ch === '"' &&
      ((delimiter !== "\t" && cell.trim().length === 0) ||
        (delimiter === "\t" && cell.length === 0 && isQuotedTsvCell(text, i)))
    ) {
      cell = "";
      inQuotes = true;
    } else if (ch === delimiter) {
      row.push(cell.trim());
      cell = "";
    } else if (ch === "\r") {
      if (text[i + 1] === "\n") i += 1;
      row.push(cell.trim());
      if (row.some((item) => item.length > 0)) rows.push(row);
      row = [];
      cell = "";
    } else if (ch === "\n") {
      row.push(cell.trim());
      if (row.some((item) => item.length > 0)) rows.push(row);
      row = [];
      cell = "";
    } else {
      cell += ch;
    }
  }
  if (inQuotes) {
    throw new Error("Обнаружена незакрытая кавычка в таблице — проверьте формат CSV/TSV.");
  }
  row.push(cell.trim());
  if (row.some((item) => item.length > 0)) rows.push(row);
  return rows;
}

/**
 * Разобрать вставленный текст TSV/CSV (из Excel, Google Sheets или файла cards.tsv).
 * Поддерживает таблицы с заголовками (RU/EN) и без заголовков (3 или 4+ колонок).
 */
export function parseTableText(rawText, existingUids = []) {
  // Не срезаем ведущие табы \t (пустая первая колонка UID), убираем только пустые крайние переводы строк.
  const text = String(rawText || "")
    .replace(/^\uFEFF/, "")
    .replace(/^(?:\r?\n)+/, "")
    .replace(/(?:\r?\n)+$/, "");
  if (!text.trim()) return [];
  const delimiter = detectDelimiter(text);
  const grid = parseDelimited(text, delimiter);
  if (!grid.length) return [];

  const firstNormalized = grid[0].map((col) => HEADER_ALIASES[normalizeHeaderName(col)] || null);
  const knownCount = firstNormalized.filter(Boolean).length;
  const hasHeader = knownCount >= 2;

  let colMap;
  let dataRows;
  if (hasHeader) {
    const seenCols = new Set();
    for (let i = 0; i < firstNormalized.length; i += 1) {
      const col = firstNormalized[i];
      if (!col) continue;
      if (seenCols.has(col)) {
        throw new Error(`Повторяющийся заголовок колонки (${col}): «${grid[0][i]}». Уберите дублирующую колонку.`);
      }
      seenCols.add(col);
    }
    colMap = firstNormalized;
    dataRows = grid.slice(1);
  } else {
    const width = grid[0].length;
    if (width === 3) {
      colMap = ["hanzi", "pinyin", "russian"];
    } else if (width >= 4 && CJK_RE.test(grid[0][0] || "") && !CJK_RE.test(grid[0][1] || "")) {
      // Если первая колонка — иероглифы, а вторая — латиница/пиньинь, считаем таблицу без UID.
      colMap = ["hanzi", "pinyin", "russian", "group", "notes"];
    } else {
      colMap = ["uid", "hanzi", "pinyin", "russian", "group", "notes"];
    }
    dataRows = grid;
  }

  // Заранее резервируем все явно указанные UID таблицы, чтобы автогенерируемый UID
  // для строки с пустым UID не занял явный UID следующей строки.
  const usedUids = new Set(existingUids.filter(Boolean));
  const uidColIndex = colMap.indexOf("uid");
  if (uidColIndex >= 0) {
    for (const raw of dataRows) {
      const explicitUid = (raw[uidColIndex] || "").trim();
      if (explicitUid) usedUids.add(explicitUid);
    }
  }

  const result = [];
  for (let idx = 0; idx < dataRows.length; idx += 1) {
    const raw = dataRows[idx];
    const row = emptyRow("");
    for (let c = 0; c < raw.length && c < colMap.length; c += 1) {
      const target = colMap[c];
      if (target) {
        const val = raw[c].trim();
        if (val || !row[target]) row[target] = val;
      }
    }
    if (!row.hanzi && !row.pinyin && !row.russian) continue;
    const rawKind = String(row.kind || "").trim();
    const normKind = rawKind ? KIND_ALIASES[rawKind.toLowerCase()] : "word";
    row.kind = normKind || rawKind || "word";
    if (!row.uid) {
      row.uid = slugifyUid(row.pinyin, result.length + 1, usedUids);
    } else {
      usedUids.add(row.uid);
    }
    result.push(row);
  }
  return result;
}

export function serializeRowsToTsv(rows) {
  const sanitize = (v) => String(v ?? "").replace(/[\t\r\n]+/g, " ").trim();
  const lines = [STUDIO_COLUMNS.join("\t")];
  for (const row of rows) {
    lines.push(STUDIO_COLUMNS.map((col) => sanitize(row[col])).join("\t"));
  }
  return `${lines.join("\n")}\n`;
}

export function createStarterRows() {
  return [
    {
      ...emptyRow("tea"),
      hanzi: "茶",
      pinyin: "cha2",
      russian: "чай",
      russian_accepted: "чайный лист",
      notes: "Например: 喝茶 (hē chá) — пить чай.",
      group: "Основы",
    },
    {
      ...emptyRow("hello"),
      hanzi: "你好",
      pinyin: "ni3hao3",
      russian: "привет",
      russian_accepted: "здравствуй|здравствуйте",
      notes: "Базовое приветствие.",
      group: "Основы",
    },
    {
      ...emptyRow("thanks"),
      hanzi: "谢谢",
      pinyin: "xie4xie0",
      russian: "спасибо",
      russian_accepted: "благодарю",
      notes: "Второй слог произносится нейтральным тоном (0).",
      group: "Основы",
    },
    {
      ...emptyRow("who"),
      hanzi: "谁",
      pinyin: "shei2",
      russian: "кто",
      pinyin_accepted: "shui2",
      notes: "В разговорной речи чаще shéi, в словарях также встречается shuí.",
      group: "Вопросы",
    },
    {
      ...emptyRow("must"),
      hanzi: "得",
      pinyin: "dei3",
      russian: "быть должным",
      russian_accepted: "должен|надо|нужно",
      context: "модальный глагол («мне нужно идти»)",
      notes: "Например: 我得上课 (wǒ děi shàngkè).",
      group: "Грамматика",
    },
    {
      ...emptyRow("rad-person"),
      hanzi: "人 / 亻",
      pinyin: "ren2",
      russian: "человек",
      kind: "radical",
      writing_target: "亻",
      context: "ключ",
      notes: "Боковая форма ключа «человек» (单人旁).",
      group: "Ключи",
    },
  ];
}
