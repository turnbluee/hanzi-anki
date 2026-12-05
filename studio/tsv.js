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

const HEADER_ALIASES = {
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
  pinyin_accepted: "pinyin_accepted",
  "доп. пиньинь": "pinyin_accepted",
  "доп пиньинь": "pinyin_accepted",
  russian_accepted: "russian_accepted",
  synonyms: "russian_accepted",
  синонимы: "russian_accepted",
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
  тема: "group",
  раздел: "group",
  audio: "audio",
  sound: "audio",
  аудио: "audio",
  озвучка: "audio",
};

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
  if (firstLine.includes("\t")) return "\t";
  const semicolons = (firstLine.match(/;/g) || []).length;
  const commas = (firstLine.match(/,/g) || []).length;
  return semicolons > commas ? ";" : ",";
}

function parseDelimited(text, delimiter) {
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
    if (ch === '"' && cell.length === 0 && delimiter !== "\t") {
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
  row.push(cell.trim());
  if (row.some((item) => item.length > 0)) rows.push(row);
  return rows;
}

/**
 * Разобрать вставленный текст TSV/CSV (из Excel, Google Sheets или файла cards.tsv).
 * Поддерживает таблицы с заголовками (RU/EN) и без заголовков (3 или 4+ колонок).
 */
export function parseTableText(rawText, existingUids = []) {
  const text = String(rawText || "").replace(/^\uFEFF/, "").trim();
  if (!text) return [];
  const delimiter = detectDelimiter(text);
  const grid = parseDelimited(text, delimiter);
  if (!grid.length) return [];

  const firstNormalized = grid[0].map((col) => HEADER_ALIASES[col.toLowerCase()] || null);
  const knownCount = firstNormalized.filter(Boolean).length;
  const hasHeader = knownCount >= 2;

  let colMap;
  let dataRows;
  if (hasHeader) {
    colMap = firstNormalized;
    dataRows = grid.slice(1);
  } else {
    // Без заголовков: если 3 колонки — hanzi, pinyin, russian; если 4+ — uid, hanzi, pinyin, russian, group, notes
    const width = grid[0].length;
    if (width === 3) {
      colMap = ["hanzi", "pinyin", "russian"];
    } else {
      colMap = ["uid", "hanzi", "pinyin", "russian", "group", "notes"];
    }
    dataRows = grid;
  }

  const usedUids = new Set(existingUids.filter(Boolean));
  const result = [];
  for (let idx = 0; idx < dataRows.length; idx += 1) {
    const raw = dataRows[idx];
    const row = emptyRow("");
    for (let c = 0; c < raw.length && c < colMap.length; c += 1) {
      const target = colMap[c];
      if (target) row[target] = raw[c].trim();
    }
    if (!row.hanzi && !row.pinyin && !row.russian) continue;
    if (!row.kind) row.kind = "word";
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
