import assert from "node:assert/strict";
import {
  createStarterRows,
  parseTableText,
  serializeRowsToTsv,
  slugifyUid,
} from "../studio/tsv.js";

// 1. Парсинг таблицы с русскими заголовками (как при копипасте из Excel / Google Sheets)
const ruExcel = [
  "Иероглиф\tПиньинь\tПеревод\tУрок\tЗаметки",
  "茶\tcha2\tчай\tУрок 1\tгорячий напиток",
  "你好\tni3hao3\tпривет\tУрок 1\tбазовое приветствие",
].join("\n");

const parsedRu = parseTableText(ruExcel);
assert.equal(parsedRu.length, 2);
assert.equal(parsedRu[0].uid, "cha2");
assert.equal(parsedRu[0].hanzi, "茶");
assert.equal(parsedRu[0].pinyin, "cha2");
assert.equal(parsedRu[0].russian, "чай");
assert.equal(parsedRu[0].group, "Урок 1");
assert.equal(parsedRu[0].notes, "горячий напиток");
assert.equal(parsedRu[1].uid, "ni3hao3");

// 2. Парсинг 3 колонок без заголовка (CSV с точкой с запятой, как в русской локали Excel)
const csvNoHeader = '书;shu1;книга\n水;shui3;"вода, жидкость"\n';
const parsedCsv = parseTableText(csvNoHeader, ["shu1"]);
assert.equal(parsedCsv.length, 2);
assert.equal(parsedCsv[0].uid, "shu1-2");
assert.equal(parsedCsv[1].russian, "вода, жидкость");

// 3. Round-trip сериализации и парсинга
const starter = createStarterRows();
const tsv = serializeRowsToTsv(starter);
const reparsed = parseTableText(tsv);
assert.equal(reparsed.length, starter.length);
assert.equal(reparsed[4].context, starter[4].context);
assert.equal(reparsed[5].kind, "radical");
assert.equal(reparsed[5].writing_target, "亻");

// 4. Уникальность автогенерируемых UID
const used = new Set(["ni3"]);
assert.equal(slugifyUid("ni3", 1, used), "ni3-2");
assert.equal(slugifyUid("", 5, used), "card-005");

console.log("studio/tsv.js: Excel/TSV/CSV parsing, RU headers, UID generation and round-trip passed");
