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

// 10. H3: равномерный TSV с сырыми кавычками (как из serializeRowsToTsv / cards.tsv) без потерь
const quotedRows = [
  { uid: "q1", hanzi: "茶", pinyin: "cha2", russian: '"раз', notes: 'сказал "привет"', kind: "word" },
  { uid: "q2", hanzi: "水", pinyin: "shui3", russian: 'вода "', notes: '"', kind: "word" },
];
const serializedQuoted = serializeRowsToTsv(quotedRows);
const reparsedQuoted = parseTableText(serializedQuoted);
assert.equal(reparsedQuoted.length, 2);
assert.equal(reparsedQuoted[0].russian, '"раз');
assert.equal(reparsedQuoted[0].notes, 'сказал "привет"');
assert.equal(reparsedQuoted[1].russian, 'вода "');
assert.equal(reparsedQuoted[1].notes, '"');

// 11. M4: таб внутри кавычек в CSV не переключает разделитель на TSV; незакрытая кавычка и дубли заголовков бросают ошибку
const csvWithTab = 'Иероглиф,Pinyin,Перевод\n茶,cha2,"чай\tнапиток"';
const parsedCsvTab = parseTableText(csvWithTab);
assert.equal(parsedCsvTab.length, 1);
assert.equal(parsedCsvTab[0].hanzi, "茶");
assert.equal(parsedCsvTab[0].russian, "чай\tнапиток");

assert.throws(() => parseTableText('Иероглиф,Pinyin,Перевод\n茶,cha2,"незакрыто'), /кавыч/i);
assert.throws(() => parseTableText("Иероглиф\tHanzi\tPinyin\tПеревод\n茶\t茶\tcha2\tчай"), /Повторяющийся заголовок колонки/);

// 12. M5: автогенерируемый UID не крадёт явный UID из следующей строки
const explicitOrder = "UID\tИероглиф\tPinyin\tПеревод\n\t茶\tcha2\tчай\ncha2\t察\tcha2\tпроверять";
const parsedOrder = parseTableText(explicitOrder);
assert.equal(parsedOrder[0].uid, "cha2-2");
assert.equal(parsedOrder[1].uid, "cha2");

// 13. L2: kind="constructor" не превращается в [Function: Object]
const protoKind = "Иероглиф\tPinyin\tПеревод\tТип\n茶\tcha2\tчай\tconstructor";
const parsedProto = parseTableText(protoKind);
assert.equal(parsedProto[0].kind, "constructor");

console.log("studio/tsv.js: Excel/TSV/CSV parsing, RU headers, UID generation and round-trip passed");
