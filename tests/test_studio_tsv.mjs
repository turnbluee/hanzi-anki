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

// 5. Многострочная ячейка из Excel / Google Sheets в TSV
const multilineTsv = 'Иероглиф\tPinyin\tПеревод\tЗаметки\n茶\tcha2\tчай\t"строка 1\nстрока 2"';
const parsedMulti = parseTableText(multilineTsv);
assert.equal(parsedMulti.length, 1);
assert.equal(parsedMulti[0].notes, "строка 1\nстрока 2");

// 6. 4 колонки без заголовка (иероглиф, pinyin, перевод, урок)
const fourCol = "茶\tcha2\tчай\tУрок 1\n你好\tni3hao3\tпривет\tУрок 1";
const parsedFour = parseTableText(fourCol);
assert.equal(parsedFour.length, 2);
assert.equal(parsedFour[0].hanzi, "茶");
assert.equal(parsedFour[0].pinyin, "cha2");
assert.equal(parsedFour[0].russian, "чай");
assert.equal(parsedFour[0].group, "Урок 1");

// 7. Ведущий таб в первой строке (пустой UID) не сдвигает последующие строки
const leadingTab = "\t茶\tcha2\tчай\nuid2\t你好\tni3hao3\tпривет";
const parsedLeading = parseTableText(leadingTab);
assert.equal(parsedLeading.length, 2);
assert.equal(parsedLeading[0].hanzi, "茶");
assert.equal(parsedLeading[1].uid, "uid2");
assert.equal(parsedLeading[1].hanzi, "你好");
assert.equal(parsedLeading[1].russian, "привет");

// 8. Собственные заголовки Studio (со звёздочками и русскими названиями) + Тип = "ключ"
const studioHeaders = [
  "Иероглиф *\tPinyin *\tПеревод *\tУрок / группа\tТип\tЧто прописывать\tДоп. pinyin\tСинонимы (через |)",
  "人 / 亻\tren2\tчеловек\tКлючи\tключ\t亻\t\tлюди",
].join("\n");
const parsedStudio = parseTableText(studioHeaders);
assert.equal(parsedStudio.length, 1);
assert.equal(parsedStudio[0].kind, "radical");
assert.equal(parsedStudio[0].writing_target, "亻");
assert.equal(parsedStudio[0].group, "Ключи");
assert.equal(parsedStudio[0].russian_accepted, "люди");

// 9. CSV с пробелом перед кавычками и ';' с запятыми внутри кавычек
const csvSpaces = 'Иероглиф, Pinyin, Перевод\n茶, cha2, "чай, напиток"';
const parsedCsvSpaces = parseTableText(csvSpaces);
assert.equal(parsedCsvSpaces[0].russian, "чай, напиток");

const csvSemicolon = '茶;cha2;"чай, заварка, лист, напиток"';
const parsedCsvSemi = parseTableText(csvSemicolon);
assert.equal(parsedCsvSemi[0].hanzi, "茶");
assert.equal(parsedCsvSemi[0].russian, "чай, заварка, лист, напиток");

console.log("studio/tsv.js: Excel/TSV/CSV parsing, RU headers, UID generation and round-trip passed");
