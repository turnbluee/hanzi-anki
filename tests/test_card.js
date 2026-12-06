"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const context = { window: {} };
vm.createContext(context);
vm.runInContext(fs.readFileSync("web/card.js", "utf8"), context);

const cards = context.window.ChineseCards;
assert.equal(cards.normalizePinyin(" BAI4 BAI0 "), "bai4bai0");
assert.equal(cards.checkPinyin("bai4bai0", "bai4bai0").ok, true);

const toneFive = cards.checkPinyin("bai4bai5", "bai4bai0");
assert.equal(toneFive.ok, false);
assert.match(toneFive.message, /тон 5 запрещён/);

for (const valid of ["ma0", "de0", "le0", "xue2sheng0", "piao4liang0"])
  assert.equal(cards.checkPinyin(valid, valid).ok, true, valid);

for (const invalid of ["ma5", "de5", "le5", "xue2sheng5", "piao4liang5", "ni33", "ma00", "'ni3", "ni3'"])
  assert.equal(cards.checkPinyin(invalid, invalid.replaceAll("5", "0")).ok, false, invalid);

assert.equal(cards.checkPinyin("ke3ai4", "ke3'ai4").ok, true);
assert.equal(cards.checkPinyin("ke3 ai4", "ke3'ai4").ok, true);
assert.equal(cards.checkPinyin("nu:3", "nv3").ok, true);
assert.equal(cards.normalizePinyin("nu\u03083"), "nv3");
assert.equal(cards.checkPinyin("nu\u03083", "nv3").ok, true);
assert.equal(cards.checkPinyin("nu\u0308\u030c", "nv3").ok, false);

// Tone-only mismatch reports a helpful hint; wrong syllables stay concise.
const toneMismatch = cards.checkPinyin("ni3hao2", "ni3hao3");
assert.equal(toneMismatch.ok, false);
assert.match(toneMismatch.message, /слоги верны, проверьте тоны/);
const sylMismatch = cards.checkPinyin("wo3hao3", "ni3hao3");
assert.equal(sylMismatch.ok, false);
assert.equal(sylMismatch.message, "Неправильно");

// Numeric-to-marked pinyin conversion follows official Hanyu Pinyin tone placement rules.
for (const [raw, marked] of [
  ["ni3hao3", "nǐ hǎo"],
  ["ke3'ai4", "kě'ài"],
  ["bai2'e2luo2si1", "bái'é luó sī"],
  ["nv3", "nǚ"],
  ["lv4", "lǜ"],
  ["liu4", "liù"],
  ["shui3", "shuǐ"],
  ["dou1", "dōu"],
  ["zhe4er0", "zhè er"],
  ["ma0", "ma"],
  ["bi3ji4ben3dian4nao3", "bǐ jì běn diàn nǎo"],
]) {
  assert.equal(cards.numericPinyinToMarked(raw), marked, raw);
}

// Verify numericPinyinToMarked succeeds without leaving digits on every card in starter TSV.
for (const file of ["examples/starter/cards.tsv"]) {
  const lines = fs.readFileSync(file, "utf8").trim().split("\n").slice(1);
  for (const line of lines) {
    const pinyin = line.split("\t")[2];
    const marked = cards.numericPinyinToMarked(pinyin);
    assert.ok(marked && !/[0-4]/.test(marked), `${file}: ${pinyin} -> ${marked}`);
  }
}

// iPadOS 13+ desktop-UA detection vs Android vs macOS desktop.
context.window.navigator = { userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", platform: "MacIntel", maxTouchPoints: 5 };
assert.equal(cards.isMobileCard(), true);
assert.equal(cards.isAndroidCard(), false);

context.window.navigator = { userAgent: "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", platform: "MacIntel", maxTouchPoints: 0 };
assert.equal(cards.isMobileCard(), false);
// macOS native Russian punctuation (Shift+7 '.', Backquote ']'/'[', Slash '/'/'?') is preserved.
assert.equal(cards.keyInLayout({ code: "Digit7", key: ".", shiftKey: true }, "ru"), null);
assert.equal(cards.keyInLayout({ code: "Backquote", key: "]" }, "ru"), null);
assert.equal(cards.keyInLayout({ code: "Backquote", key: "[", shiftKey: true }, "ru"), null);
assert.equal(cards.keyInLayout({ code: "Backquote", key: "`" }, "ru"), "ё");
assert.equal(cards.keyInLayout({ code: "Slash", key: "/" }, "ru"), null);
assert.equal(cards.keyInLayout({ code: "Slash", key: "?", shiftKey: true }, "ru"), null);
// macOS English layout typing letters still auto-maps to Russian.
assert.equal(cards.keyInLayout({ code: "KeyF", key: "a" }, "ru"), "а");
context.window.navigator = { userAgent: "Linux", platform: "Linux x86_64", maxTouchPoints: 0 };

function key(code, value, options = {}) {
  return { code, key: value, ...options };
}

const latinLetters = "qwertyuiopasdfghjklzxcvbnm";
const russianLetters = "йцукенгшщзфывапролдячсмить";
for (let index = 0; index < latinLetters.length; index++) {
  const code = "Key" + latinLetters[index].toUpperCase();
  for (const current of [latinLetters[index], russianLetters[index]]) {
    assert.equal(cards.keyInLayout(key(code, current), "en"), latinLetters[index]);
    assert.equal(cards.keyInLayout(key(code, current), "ru"), russianLetters[index]);
  }
}

for (const [code, english, russian] of [
  ["Backquote", "`", "ё"], ["BracketLeft", "[", "х"], ["BracketRight", "]", "ъ"],
  ["Semicolon", ";", "ж"], ["Quote", "'", "э"], ["Comma", ",", "б"],
  ["Period", ".", "ю"], ["Slash", "/", "."], ["Backslash", "\\", "\\"],
]) {
  assert.equal(cards.keyInLayout(key(code, english), "ru"), russian);
  assert.equal(cards.keyInLayout(key(code, russian), "en"), english);
}

for (const shiftKey of [false, true]) {
  for (const caps of [false, true]) {
    const options = { shiftKey, getModifierState: name => name === "CapsLock" && caps };
    assert.equal(cards.keyInLayout(key("KeyF", "a", options), "ru"), shiftKey !== caps ? "А" : "а");
    assert.equal(cards.keyInLayout(key("KeyF", "а", options), "en"), shiftKey !== caps ? "F" : "f");
  }
}

assert.equal(cards.keyInLayout(key("Quote", "Э", { shiftKey: true }), "en"), '"');
assert.equal(cards.keyInLayout(key("Digit2", "@", { shiftKey: true }), "ru"), '"');
assert.equal(cards.keyInLayout(key("Digit3", "№", { shiftKey: true }), "en"), "#");
for (const digit of "0123456789") {
  assert.equal(cards.keyInLayout(key("Digit" + digit, digit), "en"), digit);
  assert.equal(cards.keyInLayout(key("Digit" + digit, digit), "ru"), digit);
}
assert.equal(cards.keyInLayout(key("", "п"), "en"), "g");
assert.equal(cards.keyInLayout(key("", "g"), "ru"), "п");
assert.equal(cards.keyInLayout(key("", "Ю"), "en"), ".");
assert.equal(cards.keyInLayout(key("", "ü"), "en"), null);
for (const options of [{ ctrlKey: true }, { metaKey: true }, { altKey: true },
  { isComposing: true }, { keyCode: 229 }, { defaultPrevented: true }]) {
  assert.equal(cards.keyInLayout(key("KeyF", "а", options), "en"), null);
}
for (const value of ["Enter", "Backspace", "Delete", "ArrowLeft", "Tab", "Dead", "Unidentified"]) {
  assert.equal(cards.keyInLayout(key("", value), "ru"), null);
}

const bridgeCommands = [];
assert.equal(cards.showAnkiAnswer(), false);
context.window.pycmd = command => bridgeCommands.push(command);
assert.equal(cards.showAnkiAnswer(), true);
assert.deepEqual(bridgeCommands, ["ans"]);
let androidShowAnswerCalls = 0;
context.window.showAnswer = () => androidShowAnswerCalls++;
assert.equal(cards.showAnkiAnswer(), true);
assert.equal(androidShowAnswerCalls, 1);
assert.deepEqual(bridgeCommands, ["ans"]);
delete context.window.pycmd;
delete context.window.showAnswer;

// Alternative pinyin and primary Russian option support for universal courses.
assert.equal(cards.checkPinyin("shei2", "shei2", "shui2").ok, true);
assert.equal(cards.checkPinyin("shui2", "shei2", "shui2").ok, true);
const shuiToneErr = cards.checkPinyin("shui3", "shei2", "shui2");
assert.equal(shuiToneErr.ok, false);
assert.match(shuiToneErr.message, /тоны/);
assert.equal(cards.checkRussian("чай", "чайный лист", "чай").ok, true);
assert.equal(cards.checkRussian("чайный лист", "чайный лист", "чай").ok, true);
assert.equal(cards.checkRussian("кофе", "чайный лист", "чай").ok, false);

// Erhua display and equivalence (zhe4r <-> zher4 -> zhèr) without breaking r-initial syllables.
assert.equal(cards.numericPinyinToMarked("zhe4r"), "zhèr");
assert.equal(cards.numericPinyinToMarked("zher4"), "zhèr");
assert.equal(cards.numericPinyinToMarked("yi1dian3r"), "yī diǎnr");
assert.equal(cards.numericPinyinToMarked("yi1dianr3"), "yī diǎnr");
assert.equal(cards.numericPinyinToMarked("zhe4rde0"), "zhèr de");
assert.equal(cards.numericPinyinToMarked("zhe4r'ai4"), "zhèr'ài");
assert.equal(cards.numericPinyinToMarked("ni3ren2"), "nǐ rén");
assert.equal(cards.numericPinyinToMarked("nv3r"), "nǚr");
assert.equal(cards.checkPinyin("zhe4r", "zher4").ok, true);
assert.equal(cards.checkPinyin("zher4", "zhe4r").ok, true);
assert.equal(cards.checkPinyin("zhe4rde0", "zher4de0").ok, true);
assert.match(cards.checkPinyin("zhe3r", "zher4").message, /тоны/);
assert.equal(cards.checkPinyin("zhe4rr", "zhe4r").ok, false);

// Non-QWERTY Latin keyboards (QWERTZ/AZERTY) keep native Latin letters, digits, and ü in pinyin input.
assert.equal(cards.keyInLayout(key("KeyZ", "y"), "en"), "y");
assert.equal(cards.keyInLayout(key("KeyQ", "a"), "en"), "a");
assert.equal(cards.keyInLayout(key("Digit1", "1", { shiftKey: true }), "en"), "1");
assert.equal(cards.keyInLayout(key("BracketLeft", "ü"), "en"), null);

// Erhua before whitespace matches joined form (zhe4r an1 == zher4an1).
assert.equal(cards.checkPinyin("zhe4r an1", "zher4an1").ok, true);
assert.equal(cards.checkPinyin("zher4an1", "zhe4r an1").ok, true);

// Nasal syllabic interjections keep tone marks; syllable-boundary mismatch is not reported as tone-only.
assert.equal(cards.numericPinyinToMarked("m2"), "ḿ");
assert.equal(cards.numericPinyinToMarked("n2"), "ń");
assert.equal(cards.numericPinyinToMarked("ng2"), "ńg");
const boundaryMismatch = cards.checkPinyin("xian1", "xi1'an1");
assert.equal(boundaryMismatch.ok, false);
assert.equal(boundaryMismatch.message, "Неправильно");

// Russian NFD decomposed ё/й match NFC.
assert.equal(cards.checkRussian("е\u0308лка", "ёлка", "").ok, true);
assert.equal(cards.checkRussian("чаи\u0306", "чай", "").ok, true);

console.log("card.js: pinyin, layouts and Show Answer bridges passed");
