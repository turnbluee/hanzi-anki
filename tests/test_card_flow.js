"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const script = fs.readFileSync("web/card.js", "utf8");

// Проверяем действия пользователя через события и мост Anki.
function card(russian, pinyin, options = {}) {
  const opts = typeof options === "boolean" ? { mobile: options } : options;
  const userAgent = opts.userAgent || (opts.mobile ? "Android" : "Linux");
  const document = new EventTarget();
  const nodes = {};
  let blurCalls = 0;
  for (const id of ["field-uid", "field-pinyin", "field-russian-accepted", "russian-input",
    "pinyin-input", "russian-status", "pinyin-status", "check-answer"]) {
    const node = new EventTarget();
    let typeValue = "text";
    const typeHistory = [];
    Object.assign(node, { value: "", textContent: "", placeholder: "", hidden: false, disabled: false,
      typeHistory, classList: { add() {} },
      focus() { document.activeElement = node; },
      blur() { blurCalls += 1; if (document.activeElement === node) document.activeElement = null; } });
    Object.defineProperty(node, "type", {
      get() { return typeValue; },
      set(v) { typeHistory.push(v); typeValue = v; }
    });
    node.click = () => { if (!node.disabled) node.dispatchEvent(new Event("click")); };
    nodes[id] = node;
  }
  nodes["field-uid"].textContent = "ni-001";
  nodes["field-pinyin"].textContent = "ni3";
  nodes["field-russian-accepted"].textContent = opts.accepted || "ты";
  document.getElementById = id => nodes[id];
  document.querySelector = () => null;
  const storage = new Map();
  const flips = [];
  let pendingTimers = [];
  let nextTimerId = 1;
  const win = {
    navigator: { userAgent },
    setTimeout(fn) {
      const id = nextTimerId++;
      pendingTimers.push({ id, fn });
      return id;
    },
    clearTimeout(id) {
      pendingTimers = pendingTimers.filter(t => t.id !== id);
    }
  };
  function flushTimers() {
    const copy = pendingTimers;
    pendingTimers = [];
    copy.forEach(t => t.fn());
  }
  if (!opts.noBridge) {
    win.pycmd = command => {
      assert.equal(command, "ans");
      flips.push(JSON.parse(storage.get("chinese-ru::ni-001::zh-to-ru")));
    };
  }
  const context = { document, Event, window: win, sessionStorage: { setItem: (key, value) => storage.set(key, value), getItem: key => storage.get(key) } };
  vm.createContext(context);
  vm.runInContext(script, context);
  context.window.ChineseCards.initZhToRu();
  nodes["russian-input"].value = russian;
  nodes["pinyin-input"].value = pinyin;
  return { nodes, flips, document, storage, flushTimers, getBlurCalls: () => blurCalls, press(key = "Enter", keyOptions = {}) {
    const event = new Event("keydown", { cancelable: true });
    Object.assign(event, { key, ...keyOptions });
    document.dispatchEvent(event);
    return event;
  } };
}

for (const [russian, pinyin, focus] of [
  ["ошибка", "wrong", "russian-input"], ["ошибка", "ni3", "russian-input"], ["ты", "wrong", "pinyin-input"],
]) {
  const test = card(russian, pinyin);
  test.press();
  assert.equal(test.flips.length, 0);
  assert.equal(test.document.activeElement, test.nodes[focus]);
  test.press();
  assert.equal(test.flips.length, 1);
  assert.equal(test.flips[0].russianInput, russian);
  assert.equal(test.flips[0].pinyinInput, pinyin);
  test.press();
  assert.equal(test.flips.length, 1);
}

for (const field of ["russian-input", "pinyin-input"]) {
  const test = card("ошибка", "wrong");
  test.press();
  test.nodes[field].value = "другой неправильный ответ";
  test.press();
  assert.equal(test.flips.length, 0);
  test.press();
  assert.equal(test.flips.length, 1);
}

const corrected = card("ошибка", "wrong");
corrected.press();
corrected.nodes["russian-input"].value = "ты";
corrected.press();
assert.equal(corrected.flips.length, 0);
assert.equal(corrected.document.activeElement, corrected.nodes["pinyin-input"]);
corrected.nodes["pinyin-input"].value = "ni3";
corrected.press();
assert.equal(corrected.flips.length, 1);
assert.equal(corrected.flips[0].russianOk && corrected.flips[0].pinyinOk, true);

const correct = card("ты", "ni3");
correct.press();
assert.equal(correct.flips.length, 1);

const clicked = card("ошибка", "wrong");
clicked.nodes["check-answer"].click();
assert.equal(clicked.flips.length, 0);
clicked.press();
assert.equal(clicked.flips.length, 1);

const editedAfterSuccess = card("ты", "ni3");
editedAfterSuccess.nodes["check-answer"].click();
editedAfterSuccess.nodes["pinyin-input"].value = "wrong";
editedAfterSuccess.press();
assert.equal(editedAfterSuccess.flips.length, 0);
assert.equal(editedAfterSuccess.nodes["check-answer"].hidden, false);
editedAfterSuccess.press();
assert.equal(editedAfterSuccess.flips.length, 1);

const ignored = card("ошибка", "wrong");
ignored.press();
assert.equal(ignored.press("Escape").defaultPrevented, false);
ignored.press("Enter", { repeat: true });
ignored.press("Enter", { isComposing: true });
assert.equal(ignored.flips.length, 0);

const mobile = card("ты", "ni3", true);
assert.equal(mobile.document.activeElement, undefined);
assert.equal(mobile.nodes["russian-input"].type, "text");
assert.deepEqual(mobile.nodes["russian-input"].typeHistory, []);
assert.equal(mobile.nodes["pinyin-input"].type, "text");
assert.deepEqual(mobile.nodes["pinyin-input"].typeHistory, ["password", "text"]);
assert.equal(mobile.nodes["russian-input"].chineseCardsLayoutHandler, undefined);
assert.equal(mobile.nodes["pinyin-input"].chineseCardsLayoutHandler, undefined);
assert.equal(mobile.press().defaultPrevented, false);
assert.equal(mobile.flips.length, 0);
// Touch drag over the button must cancel both touchend and any following synthetic click.
const startEvent = new Event("touchstart");
startEvent.touches = [{ clientX: 10, clientY: 10 }];
const moveEvent = new Event("touchmove");
moveEvent.touches = [{ clientX: 10, clientY: 40 }];
const endEvent = new Event("touchend", { cancelable: true });
mobile.nodes["check-answer"].dispatchEvent(startEvent);
mobile.nodes["check-answer"].dispatchEvent(moveEvent);
mobile.nodes["check-answer"].dispatchEvent(endEvent);
mobile.nodes["check-answer"].click(); // synthetic click right after drag must be suppressed!
assert.equal(mobile.nodes["check-answer"].hidden, false);
mobile.flushTimers();
mobile.nodes["russian-input"].focus();
mobile.nodes["check-answer"].click();
assert.equal(mobile.nodes["check-answer"].hidden, true);
assert.equal(mobile.getBlurCalls(), 1);
assert.equal(mobile.flips.length, 0);
// Editing either field after a correct check must unhide the Check button on mobile.
mobile.nodes["russian-input"].value = "изменено";
mobile.nodes["russian-input"].dispatchEvent(new Event("input"));
assert.equal(mobile.nodes["check-answer"].hidden, false);
mobile.nodes["russian-input"].value = "ты";
mobile.nodes["check-answer"].click();
assert.equal(mobile.nodes["check-answer"].hidden, true);
mobile.nodes["pinyin-input"].value = "ni4";
mobile.nodes["pinyin-input"].dispatchEvent(new Event("input"));
assert.equal(mobile.nodes["check-answer"].hidden, false);

// iOS (iPhone) does NOT toggle pinyin-input to type="password" (Android-only hack).
const iphone = card("ты", "ni3", { userAgent: "iPhone" });
assert.deepEqual(iphone.nodes["pinyin-input"].typeHistory, ["text"]);
assert.deepEqual(iphone.nodes["russian-input"].typeHistory, []);

// Cards with Latin alternatives show a layout hint placeholder on desktop.
const latinCard = card("cd-диск", "xi1di4pan2", { accepted: "cd-диск|компакт-диск" });
assert.match(latinCard.nodes["russian-input"].placeholder, /RU\/EN/);
assert.equal(latinCard.nodes["russian-input"].chineseCardsLayoutHandler, undefined);

// AnkiWeb (no pycmd / showAnswer): second Enter lets native browser Enter pass through.
const ankiWeb = card("ошибка", "wrong", { noBridge: true });
assert.equal(ankiWeb.press().defaultPrevented, true);
assert.equal(ankiWeb.press().defaultPrevented, false);

console.log("card.js: Enter checks, unchanged answers, edits, focus, iOS, AnkiWeb and Escape passed");
