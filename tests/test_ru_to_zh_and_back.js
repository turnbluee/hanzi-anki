"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const script = fs.readFileSync("web/card.js", "utf8");

function makeNode(tag = "div") {
  const node = new EventTarget();
  const attrs = new Map();
  const children = [];
  let typeValue = "text";
  const typeHistory = [];
  Object.assign(node, {
    tagName: tag.toUpperCase(),
    value: "",
    textContent: "",
    className: "",
    hidden: false,
    disabled: false,
    clientWidth: 180,
    children,
    parentNode: null,
    style: { props: {}, setProperty(k, v) { this.props[k] = v; } },
    classList: {
      items: new Set(),
      add(name) { this.items.add(name); },
      contains(name) { return this.items.has(name); }
    },
    setAttribute(name, value) { attrs.set(name, String(value)); },
    getAttribute(name) { return attrs.get(name); },
    appendChild(child) { child.parentNode = node; children.push(child); return child; },
    append(...items) { items.forEach(item => node.appendChild(item)); },
    replaceChildren(...items) { children.length = 0; items.forEach(item => node.appendChild(item)); },
    querySelector() { return null; },
    typeHistory
  });
  Object.defineProperty(node, "type", {
    get() { return typeValue; },
    set(v) { typeHistory.push(v); typeValue = v; }
  });
  node.click = () => { if (!node.disabled) node.dispatchEvent(new Event("click")); };
  return node;
}

function createRuToZhEnv({ hanzi = "U盘", pinyin = "you1pan2", mobile = false, hanziData = { "盘": { strokes: [] } } } = {}) {
  const document = new EventTarget();
  const win = new EventTarget();
  const nodes = {};
  for (const id of [
    "field-uid", "field-hanzi", "field-pinyin", "field-hanzi-data",
    "writers", "writing-status", "hint",
    "retry-writing", "hint-stroke", "show-hint",
    "pinyin-input", "pinyin-status", "check-answer"
  ]) {
    const node = makeNode(id.includes("input") ? "input" : "div");
    node.focus = () => { document.activeElement = node; };
    nodes[id] = node;
  }
  nodes["field-uid"].textContent = "upan-001";
  nodes["field-hanzi"].textContent = hanzi;
  nodes["field-pinyin"].textContent = pinyin;

  document.getElementById = id => nodes[id] || null;
  document.querySelector = () => null;
  document.querySelectorAll = () => [];
  document.createElement = tag => makeNode(tag);

  const writers = [];
  const HanziWriter = {
    create(square, char, options) {
      const instance = {
        square,
        char,
        options,
        quizOptions: null,
        paused: 0,
        cancelled: 0,
        animated: 0,
        highlighted: [],
        dimensions: [{ width: options.width, height: options.height }],
        pauseAnimation() { this.paused += 1; },
        cancelQuiz() { this.cancelled += 1; },
        updateDimensions(dims) { this.dimensions.push(dims); },
        highlightStroke(strokeNum) { this.highlighted.push(strokeNum); },
        animateCharacter(opts) {
          this.animated += 1;
          if (opts && opts.onComplete) opts.onComplete();
        },
        quiz(quizOptions) {
          this.quizOptions = quizOptions;
        }
      };
      writers.push(instance);
      return instance;
    }
  };

  const storage = new Map();
  const flips = [];
  win.navigator = { userAgent: mobile ? "Android" : "Linux" };
  win.HANZI_DATA = hanziData;
  win.setTimeout = fn => { fn(); return 1; };
  win.pycmd = command => {
    assert.equal(command, "ans");
    flips.push(JSON.parse(storage.get("chinese-ru::upan-001::ru-to-zh")));
  };

  const context = {
    document,
    window: win,
    Event,
    HanziWriter,
    sessionStorage: { setItem: (k, v) => storage.set(k, v), getItem: k => storage.get(k), removeItem: k => storage.delete(k) }
  };
  vm.createContext(context);
  vm.runInContext(script, context);
  context.window.ChineseCards.initRuToZh();

  function press(key = "Enter", options = {}) {
    const event = new Event("keydown", { cancelable: true });
    Object.assign(event, { key, ...options });
    document.dispatchEvent(event);
    return event;
  }

  return { context, document, win, nodes, writers, storage, flips, press };
}

// 1. Only CJK characters create writers; deferred feedback; leniency & backwards settings.
{
  const env = createRuToZhEnv({ hanzi: "U盘", pinyin: "you1pan2" });
  assert.equal(env.writers.length, 1);
  assert.equal(env.writers[0].char, "盘");
  assert.equal(env.writers[0].options.showOutline, false);
  assert.equal(env.writers[0].quizOptions.leniency, 1.5);
  assert.equal(env.writers[0].quizOptions.acceptBackwardsStrokes, false);
  assert.deepEqual(env.nodes["pinyin-input"].typeHistory, ["text"]);

  // Multi-form radicals (separated by '/') only require writing the primary form before '/'.
  const radicalEnv = createRuToZhEnv({
    hanzi: "网 / 罒 / 罓 / ⺳ / 罔",
    pinyin: "wang3",
    hanziData: { "网": { strokes: [] }, "罒": { strokes: [] } }
  });
  assert.equal(radicalEnv.writers.length, 1);
  assert.equal(radicalEnv.writers[0].char, "网");

  // Mistakes do not display feedback until Check is pressed.
  env.writers[0].quizOptions.onMistake();
  assert.equal(env.nodes["writing-status"].textContent, "");

  // Check reports incomplete writing and focuses pinyin if wrong.
  env.nodes["pinyin-input"].value = "wrong";
  env.press("Enter");
  assert.equal(env.flips.length, 0);
  assert.match(env.nodes["writing-status"].textContent, /Не все иероглифы завершены \(ошибок: 1\)/);
  assert.equal(env.document.activeElement, env.nodes["pinyin-input"]);
  assert.equal(env.nodes["check-answer"].hidden, false);

  // Second Enter with unchanged state flips the card.
  env.press("Enter");
  assert.equal(env.flips.length, 1);
}

// 2. Erase preserves pinyin input/status and cancels animation + quiz; resize updates dimensions.
{
  const env = createRuToZhEnv({ hanzi: "你好", pinyin: "ni3hao3", hanziData: { "你": {}, "好": {} } });
  assert.equal(env.writers.length, 2);
  env.nodes["pinyin-input"].value = "ni3hao3";
  env.nodes["pinyin-status"].textContent = "Pinyin: Правильно";
  env.writers[0].square.clientWidth = 144;
  env.win.dispatchEvent(new Event("resize"));
  const resized = env.writers[0].dimensions.at(-1);
  assert.equal(resized.width, 144);
  assert.equal(resized.height, 144);
  const dimsCount = env.writers[0].dimensions.length;
  // Unchanged width on resize (e.g. mobile keyboard height change) must NOT re-render SVG.
  env.win.dispatchEvent(new Event("resize"));
  assert.equal(env.writers[0].dimensions.length, dimsCount);

  env.nodes["retry-writing"].click();
  assert.equal(env.writers[0].paused, 1);
  assert.equal(env.writers[0].cancelled, 1);
  assert.equal(env.nodes["retry-writing"].hidden, false);
  assert.equal(env.nodes["pinyin-input"].value, "ni3hao3");
  assert.equal(env.nodes["pinyin-status"].textContent, "Pinyin: Правильно");

  // Complete both writers with 0 mistakes + Enter flips immediately and hides check button.
  const activeWriters = env.writers.slice(-2);
  activeWriters.forEach(w => w.quizOptions.onComplete());
  env.press("Enter");
  assert.equal(env.nodes["check-answer"].hidden, true);
  assert.equal(env.flips.length, 1);
  assert.equal(env.flips[0].writingPerfect, true);
  assert.equal(env.flips[0].pinyinOk, true);
}

// 3. Hint animates, shows outline, reveals pinyin (marked + numeric), and marks check as "с подсказкой".
{
  const env = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: { "你": { strokes: ["a", "b", "c"] } } });
  // Single-stroke hint tracks onCorrectStroke and calls highlightStroke(nextStroke) without showing a spoiler counter.
  env.writers[0].quizOptions.onCorrectStroke();
  env.nodes["hint-stroke"].click();
  assert.deepEqual(env.writers[0].highlighted, [1]);
  assert.equal(env.writers[0].square.children.length, 0);

  env.nodes["show-hint"].click();
  assert.equal(env.nodes["hint"].hidden, false);
  assert.equal(env.nodes["hint"].children[0].textContent, "nǐ");
  assert.equal(env.nodes["hint"].children[1].textContent, "· ni3");
  assert.equal(env.nodes["show-hint"].textContent, "Скрыть подсказку");
  const hintedWriter = env.writers.at(-1);
  assert.equal(hintedWriter.options.showOutline, true);
  assert.equal(hintedWriter.animated, 1);

  hintedWriter.quizOptions.onComplete();
  env.nodes["pinyin-input"].value = "ni3";
  env.nodes["check-answer"].click();
  assert.match(env.nodes["writing-status"].textContent, /с подсказкой/);
  assert.match(env.nodes["pinyin-status"].textContent, /с подсказкой/);
  assert.equal(env.nodes["check-answer"].hidden, false);
  const saved = JSON.parse(env.storage.get("chinese-ru::upan-001::ru-to-zh"));
  assert.equal(saved.hintUsed, true);
  assert.equal(saved.writingPerfect, false);
  assert.equal(saved.pinyinOk, false);
}

// 3b. Dark-mode CSS variables are forwarded into HanziWriter colors.
{
  const env = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: { "你": { strokes: ["a"] } } });
  const darkVars = {
    "--hw-stroke": "#e8eaed",
    "--hw-drawing": "#ffffff",
    "--hw-outline": "#4a505c",
    "--hw-highlight": "#88b4ff"
  };
  env.win.getComputedStyle = () => ({ getPropertyValue: name => darkVars[name] || "" });
  env.context.window.ChineseCards.initRuToZh();
  const darkWriter = env.writers.at(-1);
  assert.equal(darkWriter.options.strokeColor, "#e8eaed");
  assert.equal(darkWriter.options.drawingColor, "#ffffff");
  assert.equal(darkWriter.options.outlineColor, "#4a505c");
  assert.equal(darkWriter.options.highlightColor, "#88b4ff");
}

// 4. Missing HANZI_DATA shows a clear error instead of throwing.
{
  const env = createRuToZhEnv({ hanzi: "龘", pinyin: "da2", hanziData: {} });
  assert.equal(env.writers.length, 0);
  assert.match(env.nodes["writing-status"].textContent, /Не загружены данные прописи.*龘/);
}

// 5. Mobile prepareAnswerInput toggles password -> text; desktop stays text.
{
  const mobileEnv = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", mobile: true, hanziData: { "你": {} } });
  assert.deepEqual(mobileEnv.nodes["pinyin-input"].typeHistory, ["password", "text"]);
}

// 6. initBack renders results without duplicating rows, and initPronunciationAudio handles F8 & touch.
{
  const document = new EventTarget();
  const win = new EventTarget();
  const answerResults = makeNode("div");
  const uidNode = makeNode("span");
  uidNode.textContent = "ni-001";

  const playButton = makeNode("button");
  const audioNode = makeNode("audio");
  let playCalls = 0;
  let pauseCalls = 0;
  audioNode.currentTime = 5;
  audioNode.pause = () => { pauseCalls += 1; };
  audioNode.play = () => { playCalls += 1; return Promise.resolve(); };
  const wrapper = makeNode("div");
  wrapper.append(playButton, audioNode);
  wrapper.querySelector = sel => (sel === "audio" ? audioNode : null);

  let answerSidePresent = true;
  document.getElementById = id => (id === "answer-results" ? answerResults : (id === "field-uid" ? uidNode : null));
  document.querySelector = sel => {
    if (sel === ".pronunciation-play") return playButton;
    if (sel === ".answer-side .pronunciation-play") return answerSidePresent ? playButton : null;
    if (sel === ".answer-side") return answerSidePresent ? wrapper : null;
    return null;
  };
  document.querySelectorAll = sel => (sel === ".pronunciation-play" ? [playButton] : []);
  document.createElement = tag => makeNode(tag);

  const storage = new Map();
  storage.set("chinese-ru::ni-001::ru-to-zh", JSON.stringify({
    checked: true,
    writingComplete: true,
    writingPerfect: false,
    totalMistakes: 0,
    pinyinInput: "ni3",
    pinyinOk: false,
    hintUsed: true
  }));

  win.navigator = { userAgent: "Linux" };
  win.setTimeout = () => 1; // keep touchHandled=true to test ghost-click suppression

  const context = {
    document,
    window: win,
    Event,
    sessionStorage: { setItem: (k, v) => storage.set(k, v), getItem: k => storage.get(k), removeItem: k => storage.delete(k) }
  };
  vm.createContext(context);
  vm.runInContext(script, context);

  context.window.ChineseCards.initBack("ru-to-zh");
  assert.equal(answerResults.children.length, 2);
  // Second initBack must clear old rows instead of duplicating.
  context.window.ChineseCards.initBack("ru-to-zh");
  assert.equal(answerResults.children.length, 2);
  assert.match(answerResults.children[0].children[0].textContent, /с подсказкой/);

  // F8 replays audio; repeat does not replay.
  const f8 = new Event("keydown", { cancelable: true });
  Object.assign(f8, { key: "F8" });
  document.dispatchEvent(f8);
  assert.equal(playCalls, 1);
  assert.equal(pauseCalls, 1);
  assert.equal(audioNode.currentTime, 0);

  const f8Repeat = new Event("keydown", { cancelable: true });
  Object.assign(f8Repeat, { key: "F8", repeat: true });
  document.dispatchEvent(f8Repeat);
  assert.equal(playCalls, 1);

  // Touch tap plays once and suppresses ghost click.
  const ts = new Event("touchstart");
  ts.touches = [{ clientX: 5, clientY: 5 }];
  playButton.dispatchEvent(ts);
  playButton.dispatchEvent(new Event("touchend", { cancelable: true }));
  playButton.click();
  assert.equal(playCalls, 2);

  // Switching away to another deck self-cleans the F8 document listener.
  answerSidePresent = false;
  const f8AfterLeave = new Event("keydown", { cancelable: true });
  Object.assign(f8AfterLeave, { key: "F8" });
  document.dispatchEvent(f8AfterLeave);
  assert.equal(win.chineseCardsAudioKey, undefined);
}

// 7. Lazy/cached loading of _hanzi-data-*.js avoids re-parsing 872 KB, deduplicates in-flight loads,
//    and ignores stale callbacks after fast card flips.
{
  const env = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: undefined });
  const head = makeNode("head");
  const loadedScripts = [];
  head.appendChild = node => {
    loadedScripts.push(node);
    return node;
  };
  env.nodes["field-hanzi-data"].setAttribute("data-src", "_hanzi-data-1111111111.js");
  env.document.head = head;

  // Two concurrent card loads with the same src only append ONE <script>.
  env.context.window.ChineseCards.initRuToZh();
  env.context.window.ChineseCards.initRuToZh();
  assert.equal(loadedScripts.length, 1);
  assert.equal(loadedScripts[0].src, "_hanzi-data-1111111111.js");

  // Completing the script only initializes writers for the LATEST session (1 writer, not 2).
  env.win.HANZI_DATA = { "你": { strokes: ["a"] } };
  const writersBefore = env.writers.length;
  loadedScripts[0].onload();
  assert.equal(env.writers.length - writersBefore, 1);
  assert.equal(env.win.HANZI_DATA_SRC, "_hanzi-data-1111111111.js");

  // Next card with same hash reuses cached window.HANZI_DATA without loading again.
  env.context.window.ChineseCards.initRuToZh();
  assert.equal(loadedScripts.length, 1);

  // Updated deck with a new hash reloads, and flipping to Back before onload does NOT crash!
  env.nodes["field-hanzi-data"].setAttribute("data-src", "_hanzi-data-2222222222.js");
  env.context.window.ChineseCards.initRuToZh();
  assert.equal(loadedScripts.length, 2);
  env.context.window.ChineseCards.initBack("ru-to-zh");
  const origWriters = env.nodes["writers"];
  env.nodes["writers"] = null; // Back side has no #writers!
  const beforeStale = env.writers.length;
  loadedScripts[1].onload(); // Must NOT throw TypeError or render stale writers!
  assert.equal(env.writers.length, beforeStale);
  env.nodes["writers"] = origWriters;
}

// 8. Back side: auto-evaluates unchecked drafts, formats marked+numeric pinyin, and replays strokes lazily.
{
  const document = new EventTarget();
  const win = new EventTarget();
  const head = makeNode("head");
  const injected = [];
  head.appendChild = node => {
    injected.push(node.src);
    if (node.src.includes("hanzi-writer")) {
      win.HanziWriter = {
        create(square, char, opts) {
          const w = { square, char, opts, animated: 0, pauseAnimation() {}, animateCharacter() { this.animated += 1; } };
          backWriters.push(w);
          return w;
        }
      };
    } else if (node.src.includes("hanzi-data")) {
      win.HANZI_DATA = { "你": { strokes: ["a"] }, "好": { strokes: ["b"] } };
    }
    if (node.onload) node.onload();
    return node;
  };
  const backWriters = [];
  const answerResults = makeNode("div");
  const answerPinyin = makeNode("div");
  answerPinyin.textContent = "ni3hao3";
  const hanziStandard = makeNode("span");
  hanziStandard.textContent = "你好";
  const replayButton = makeNode("button");
  const backWritersHost = makeNode("div");
  backWritersHost.hidden = true;
  const uidNode = makeNode("span");
  uidNode.textContent = "nihao-001";
  const pinyinField = makeNode("span");
  pinyinField.textContent = "ni3hao3";
  const acceptedField = makeNode("span");
  acceptedField.textContent = "привет|здравствуйте";
  const dataRef = makeNode("span");
  dataRef.setAttribute("data-src", "_hanzi-data-aaa.js");
  const writerRef = makeNode("span");
  writerRef.setAttribute("data-src", "_hanzi-writer-bbb.min.js");

  const map = {
    "answer-results": answerResults,
    "field-uid": uidNode,
    "field-pinyin": pinyinField,
    "field-russian-accepted": acceptedField,
    "field-hanzi-data": dataRef,
    "field-hanzi-writer": writerRef,
    "replay-strokes": replayButton,
    "back-writers": backWritersHost
  };
  document.head = head;
  document.getElementById = id => map[id] || null;
  document.querySelector = sel => {
    if (sel === ".answer-side .answer-pinyin") return answerPinyin;
    if (sel === ".answer-side .hanzi-standard") return hanziStandard;
    return null;
  };
  document.querySelectorAll = () => [];
  document.createElement = tag => makeNode(tag);

  const storage = new Map();
  // Unchecked draft saved when student typed answers and flipped directly without clicking "Проверить".
  storage.set("chinese-ru::nihao-001::zh-to-ru", JSON.stringify({
    direction: "zh-to-ru",
    checked: false,
    draft: true,
    hasAttempt: true,
    russianInput: "привет",
    pinyinInput: "ni3hao3"
  }));
  win.navigator = { userAgent: "Linux" };

  const context = {
    document,
    window: win,
    Event,
    sessionStorage: { setItem: (k, v) => storage.set(k, v), getItem: k => storage.get(k), removeItem: k => storage.delete(k) }
  };
  vm.createContext(context);
  vm.runInContext(script, context);

  context.window.ChineseCards.initBack("zh-to-ru");
  // Pinyin displayed with diacritics + numeric.
  assert.equal(answerPinyin.children[0].textContent, "nǐ hǎo");
  assert.equal(answerPinyin.children[1].textContent, "· ni3hao3");
  // Draft auto-evaluated (2 rows + draft note).
  assert.equal(answerResults.children.length, 3);
  assert.equal(answerResults.children[0].children[1].textContent, "правильно");
  assert.equal(answerResults.children[1].children[1].textContent, "правильно");
  assert.match(answerResults.children[2].textContent, /автоматически/);

  // Clicking "Порядок черт" lazy-loads writer + data and animates both characters.
  assert.equal(injected.length, 0);
  replayButton.click();
  assert.equal(backWritersHost.hidden, false);
  assert.deepEqual(injected, ["_hanzi-writer-bbb.min.js", "_hanzi-data-aaa.js"]);
  assert.equal(backWriters.length, 2);
  assert.equal(backWriters[0].animated, 1);
  assert.equal(backWriters[1].animated, 1);

  // Clicking "Порядок черт" when window.HanziWriter is ALREADY loaded (e.g., ru-to-zh back)
  // must NOT inject a second _hanzi-writer script.
  const injectedBefore = injected.length;
  replayButton.click(); // hide
  assert.equal(backWritersHost.hidden, true);
  replayButton.click(); // show again
  assert.equal(injected.length, injectedBefore);
}

// 9. Regression: stroke hint only taints writing (not pinyin), post-check strokes save draft
//    & unhide Check, initBack cleans up active front writers, and old WebView without replaceChildren works.
{
  const env = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: { "你": { strokes: ["a", "b"] } } });
  // Simulate iOS 13 / old WebView where replaceChildren is undefined.
  env.nodes["writers"].replaceChildren = undefined;
  env.nodes["hint"].replaceChildren = undefined;
  env.context.window.ChineseCards.initRuToZh();
  const writer = env.writers.at(-1);

  // Use single-stroke hint only (NOT full "Подсказка").
  env.nodes["hint-stroke"].click();
  writer.quizOptions.onCorrectStroke();
  env.nodes["pinyin-input"].value = "ni3";
  env.nodes["check-answer"].click();
  // Writing is marked with hint, while valid pinyin remains ok!
  assert.match(env.nodes["writing-status"].textContent, /с подсказкой/);
  assert.equal(env.nodes["pinyin-status"].textContent, "Pinyin: Правильно");
  const checkedState = JSON.parse(env.storage.get("chinese-ru::upan-001::ru-to-zh"));
  assert.equal(checkedState.writingHintUsed, true);
  assert.equal(checkedState.pinyinHintUsed, false);
  assert.equal(checkedState.writingPerfect, false);
  assert.equal(checkedState.pinyinOk, true);

  // Completing remaining strokes AFTER first check still updates draft and unhides Check button.
  env.nodes["check-answer"].hidden = true;
  writer.quizOptions.onComplete();
  assert.equal(env.nodes["check-answer"].hidden, false);
  const postDraft = JSON.parse(env.storage.get("chinese-ru::upan-001::ru-to-zh"));
  assert.equal(postDraft.draft, true);
  assert.equal(postDraft.writingComplete, true);
  assert.equal(postDraft.writingHintUsed, true);
  assert.equal(postDraft.pinyinHintUsed, false);

  // Flipping to Back cleans up active front writers and auto-evaluates draft with separated hints.
  const answerResults = makeNode("div");
  answerResults.replaceChildren = undefined;
  env.nodes["answer-results"] = answerResults;
  env.context.window.ChineseCards.initBack("ru-to-zh");
  assert.equal(writer.paused, 1);
  assert.equal(writer.cancelled, 1);
  assert.equal(answerResults.children.length, 3);
  assert.match(answerResults.children[0].children[0].textContent, /с подсказкой/);
  assert.equal(answerResults.children[0].children[1].textContent, "неправильно");
  assert.doesNotMatch(answerResults.children[1].children[0].textContent, /с подсказкой/);
  assert.equal(answerResults.children[1].children[1].textContent, "правильно");
}

// 10. Regression: back-side replay skips injecting _hanzi-writer when global HanziWriter already exists.
{
  const env = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: { "你": { strokes: ["a"] } } });
  const head = makeNode("head");
  const injected = [];
  head.appendChild = node => {
    injected.push(node.src);
    if (node.onload) node.onload();
    return node;
  };
  env.document.head = head;
  const replayButton = makeNode("button");
  const backWritersHost = makeNode("div");
  backWritersHost.hidden = true;
  const hanziStandard = makeNode("span");
  hanziStandard.textContent = "你";
  const writerRef = makeNode("span");
  writerRef.setAttribute("data-src", "_hanzi-writer-already-loaded.min.js");
  const answerResults = makeNode("div");
  env.nodes["replay-strokes"] = replayButton;
  env.nodes["back-writers"] = backWritersHost;
  env.nodes["field-hanzi-writer"] = writerRef;
  env.nodes["answer-results"] = answerResults;
  env.document.querySelector = sel => (sel === ".answer-side .hanzi-standard" ? hanziStandard : null);

  env.context.window.ChineseCards.initBack("ru-to-zh");
  replayButton.click();
  assert.deepEqual(injected, []);
  assert.equal(backWritersHost.hidden, false);
}

// 11. Regression: mobile blur on Hint / Stroke-hint / Erase, early Hint click before _hanzi-data
//     loads, back-side replay hide-before-load & missing-char error, and whitespace-only "(пусто)".
{
  // 11a. Mobile blur on action buttons.
  const mobileEnv = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", mobile: true, hanziData: { "你": { strokes: ["a"] } } });
  let blurCount = 0;
  mobileEnv.nodes["pinyin-input"].blur = () => {
    blurCount += 1;
    mobileEnv.document.activeElement = null;
  };
  for (const id of ["hint-stroke", "show-hint", "retry-writing"]) {
    mobileEnv.nodes["pinyin-input"].focus();
    mobileEnv.nodes[id].click();
  }
  assert.equal(blurCount, 3);

  // 11b. Early click on "Подсказка" while _hanzi-data is still loading animates once on onload.
  const earlyEnv = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: undefined });
  const earlyHead = makeNode("head");
  const earlyScripts = [];
  earlyHead.appendChild = node => { earlyScripts.push(node); return node; };
  earlyEnv.nodes["field-hanzi-data"].setAttribute("data-src", "_hanzi-data-early.js");
  earlyEnv.nodes["writing-status"].textContent = "";
  earlyEnv.document.head = earlyHead;
  earlyEnv.context.window.ChineseCards.initRuToZh();
  assert.equal(earlyScripts.length, 1);
  earlyEnv.nodes["show-hint"].click();
  assert.equal(earlyEnv.nodes["writing-status"].textContent, "");
  assert.equal(earlyScripts.length, 1);
  earlyEnv.win.HANZI_DATA = { "你": { strokes: ["a"] } };
  const beforeOnload = earlyEnv.writers.length;
  earlyScripts[0].onload();
  assert.equal(earlyEnv.writers.length - beforeOnload, 1);
  assert.equal(earlyEnv.writers.at(-1).animated, 1);
  assert.equal(earlyEnv.writers.at(-1).options.showOutline, true);

  // 11c. Back-side replay: Hide before async load cancels render; Show->Hide->Show renders once;
  //      missing characters show explicit error message.
  const backEnv = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: undefined });
  const backHead = makeNode("head");
  const backScripts = [];
  backHead.appendChild = node => { backScripts.push(node); return node; };
  backEnv.document.head = backHead;
  const replayBtn = makeNode("button");
  const backHost = makeNode("div");
  backHost.hidden = true;
  const standardSpan = makeNode("span");
  standardSpan.textContent = "你";
  const dataSpan = makeNode("span");
  dataSpan.setAttribute("data-src", "_hanzi-data-race.js");
  const resultsNode = makeNode("div");
  backEnv.nodes["replay-strokes"] = replayBtn;
  backEnv.nodes["back-writers"] = backHost;
  backEnv.nodes["field-hanzi-data"] = dataSpan;
  backEnv.nodes["answer-results"] = resultsNode;
  backEnv.document.querySelector = sel => (sel === ".answer-side .hanzi-standard" ? standardSpan : null);
  // Whitespace-only input displays as "(пусто)".
  backEnv.storage.set("chinese-ru::upan-001::zh-to-ru", JSON.stringify({
    checked: true,
    russianInput: "   ",
    russianOk: false,
    pinyinInput: "  ",
    pinyinOk: false
  }));
  backEnv.context.window.ChineseCards.initBack("zh-to-ru");
  assert.equal(resultsNode.children[0].children[0].textContent, "Введённый перевод: (пусто)");
  assert.equal(resultsNode.children[1].children[0].textContent, "Введённый pinyin: (пусто)");

  // Show then immediately Hide before script finishes loading -> onload must NOT render!
  replayBtn.click();
  replayBtn.click();
  assert.equal(backHost.hidden, true);
  assert.equal(backScripts.length, 1);
  backEnv.win.HANZI_DATA = { "你": { strokes: ["a"] } };
  const writersBeforeRace = backEnv.writers.length;
  backScripts[0].onload();
  assert.equal(backEnv.writers.length, writersBeforeRace);
  assert.equal(backHost.children.length, 0);

  // Missing character in loaded HANZI_DATA shows explicit error instead of empty block.
  backEnv.win.HANZI_DATA = {};
  replayBtn.click();
  assert.equal(backHost.hidden, false);
  assert.equal(backHost.children.length, 1);
  assert.match(backHost.children[0].textContent, /Данные прописи недоступны/);
}

// 12. Multi-course WebView isolation: A -> B -> A with late onload, course-scoped drafts,
//     explicit field-writing-target, and field-pinyin-accepted.
{
  const env = createRuToZhEnv({ hanzi: "人 / 亻", pinyin: "ren2", hanziData: undefined });
  const head = makeNode("head");
  const scripts = [];
  head.appendChild = node => { scripts.push(node); return node; };
  env.document.head = head;

  const courseField = makeNode("span");
  const targetField = makeNode("span");
  const pyAcceptedField = makeNode("span");
  env.nodes["field-course-id"] = courseField;
  env.nodes["field-writing-target"] = targetField;
  env.nodes["field-pinyin-accepted"] = pyAcceptedField;

  // Course A: explicit writing_target = 亻 (not 人), uid = shared-001, _hanzi-data-aaa.js
  courseField.textContent = "course-a";
  env.nodes["field-uid"].textContent = "shared-001";
  env.nodes["field-hanzi"].textContent = "人 / 亻";
  targetField.textContent = "亻";
  env.nodes["field-pinyin"].textContent = "shei2";
  pyAcceptedField.textContent = "shui2";
  env.nodes["field-hanzi-data"].setAttribute("data-src", "_hanzi-data-aaa.js");

  env.context.window.ChineseCards.initRuToZh();
  assert.equal(scripts.length, 1);
  assert.equal(scripts[0].src, "_hanzi-data-aaa.js");

  // User switches to Course B BEFORE Course A's script finishes loading!
  courseField.textContent = "course-b";
  env.nodes["field-uid"].textContent = "shared-001";
  env.nodes["field-hanzi"].textContent = "茶";
  targetField.textContent = "茶";
  env.nodes["field-pinyin"].textContent = "cha2";
  pyAcceptedField.textContent = "";
  env.nodes["field-hanzi-data"].setAttribute("data-src", "_hanzi-data-bbb.js");
  env.nodes["pinyin-input"].value = "cha2";

  env.context.window.ChineseCards.initRuToZh();
  assert.equal(scripts.length, 2);
  assert.equal(scripts[1].src, "_hanzi-data-bbb.js");

  // Course B script finishes first.
  const dataB = { "茶": { strokes: ["b1"] } };
  env.win.HANZI_DATA = dataB;
  env.win.HANZI_DATA_BY_SRC = env.win.HANZI_DATA_BY_SRC || {};
  env.win.HANZI_DATA_BY_SRC["_hanzi-data-bbb.js"] = dataB;
  const writersBeforeB = env.writers.length;
  scripts[1].onload();
  assert.equal(env.writers.length - writersBeforeB, 1);
  assert.equal(env.writers.at(-1).char, "茶");

  // Course A script arrives LATE while Course B is active: must NOT clobber Course B!
  const dataA = { "亻": { strokes: ["a1"] } };
  env.win.HANZI_DATA = dataA;
  env.win.HANZI_DATA_BY_SRC["_hanzi-data-aaa.js"] = dataA;
  const writersBeforeLateA = env.writers.length;
  scripts[0].onload();
  assert.equal(env.writers.length, writersBeforeLateA);

  // Course B's draft is stored under collision-free key, isolated from Course A.
  const keyB = "hc::" + JSON.stringify(["course-b", "shared-001", "ru-to-zh"]);
  const keyA = "hc::" + JSON.stringify(["course-a", "shared-001", "ru-to-zh"]);
  env.nodes["check-answer"].click();
  assert.equal(JSON.parse(env.storage.get(keyB)).pinyinOk, true);
  assert.equal(JSON.parse(env.storage.get(keyA)).checked, false);

  // User returns to Course A: _hanzi-data-aaa.js is already cached in HANZI_DATA_BY_SRC -> no new <script>!
  courseField.textContent = "course-a";
  env.nodes["field-hanzi"].textContent = "人 / 亻";
  targetField.textContent = "亻";
  env.nodes["field-pinyin"].textContent = "shei2";
  pyAcceptedField.textContent = "shui2";
  env.nodes["field-hanzi-data"].setAttribute("data-src", "_hanzi-data-aaa.js");
  env.nodes["pinyin-input"].value = "shui2";

  const writersBeforeReturnA = env.writers.length;
  env.context.window.ChineseCards.initRuToZh();
  assert.equal(scripts.length, 2);
  assert.equal(env.writers.length - writersBeforeReturnA, 1);
  assert.equal(env.writers.at(-1).char, "亻");
  env.nodes["check-answer"].click();
  assert.equal(JSON.parse(env.storage.get(keyA)).pinyinOk, true);
}

// 13. Back stroke replay button hides immediately when HANZI_DATA is already loaded
//     and contains none of the card's characters (e.g. rare char with writing_target = "-").
{
  const env = createRuToZhEnv({ hanzi: "龘", pinyin: "da2", hanziData: { "茶": { strokes: ["a"] } } });
  const replayBtn = makeNode("button");
  const backHost = makeNode("div");
  backHost.hidden = true;
  const standardSpan = makeNode("span");
  standardSpan.textContent = "龘";
  const resultsNode = makeNode("div");
  env.nodes["replay-strokes"] = replayBtn;
  env.nodes["back-writers"] = backHost;
  env.nodes["answer-results"] = resultsNode;
  env.document.querySelector = sel => (sel === ".answer-side .hanzi-standard" ? standardSpan : null);
  env.context.window.ChineseCards.initBack("zh-to-ru");
  assert.equal(replayBtn.hidden, true);
}

// 14. Toggling show-hint preserves already-drawn strokes when writers support showOutline/hideOutline;
//     back stroke replay uses field-writing-target when Hanzi has missing chars.
{
  const env = createRuToZhEnv({ hanzi: "你好", pinyin: "ni3hao3", hanziData: { "你": { strokes: ["a"] }, "好": { strokes: ["b"] } } });
  const outlined = [];
  env.writers.forEach(w => {
    w.showOutline = () => { outlined.push(["show", w.char]); };
    w.hideOutline = () => { outlined.push(["hide", w.char]); };
  });
  const initialCount = env.writers.length;
  env.writers[0].quizOptions.onCorrectStroke();
  env.writers[0].quizOptions.onComplete();

  env.nodes["show-hint"].click();
  // Writers were NOT destroyed and recreated!
  assert.equal(env.writers.length, initialCount);
  assert.deepEqual(outlined, [["show", "你"], ["show", "好"]]);
  // Completed square was not re-animated; incomplete square with 0 strokes was animated.
  assert.equal(env.writers[0].animated, 0);
  assert.equal(env.writers[1].animated, 1);

  env.nodes["show-hint"].click();
  assert.equal(env.writers.length, initialCount);
  assert.deepEqual(outlined.slice(-2), [["hide", "你"], ["hide", "好"]]);

  // Back side uses field-writing-target even when Hanzi char lacks stroke data.
  const targetSpan = makeNode("span");
  targetSpan.textContent = "你";
  const standardSpan = makeNode("span");
  standardSpan.textContent = "龘";
  const replayBtn = makeNode("button");
  const backHost = makeNode("div");
  backHost.hidden = true;
  env.nodes["field-writing-target"] = targetSpan;
  env.nodes["replay-strokes"] = replayBtn;
  env.nodes["back-writers"] = backHost;
  env.nodes["answer-results"] = makeNode("div");
  env.document.querySelector = sel => (sel === ".answer-side .hanzi-standard" ? standardSpan : null);
  env.context.window.ChineseCards.initBack("ru-to-zh");
  assert.equal(replayBtn.hidden, false);
  replayBtn.click();
  assert.equal(env.writers.at(-1).char, "你");
}

// 15. H7: createTrackedWriter removes leaked document mouseup/touchend listeners on writer cleanup.
{
  const env = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: { "你": { strokes: ["a"] } } });
  const docListeners = new Map();
  const origAdd = env.document.addEventListener.bind(env.document);
  const origRemove = env.document.removeEventListener.bind(env.document);
  env.document.addEventListener = (type, fn, opts) => {
    if (!docListeners.has(type)) docListeners.set(type, new Set());
    docListeners.get(type).add(fn);
    return origAdd(type, fn, opts);
  };
  env.document.removeEventListener = (type, fn, opts) => {
    if (docListeners.has(type)) docListeners.get(type).delete(fn);
    return origRemove(type, fn, opts);
  };
  env.win.HanziWriter = {
    create(square, char) {
      const onUp = () => {};
      env.document.addEventListener("mouseup", onUp);
      env.document.addEventListener("touchend", onUp);
      return { square, char, cancelQuiz() {}, quiz() {}, hideOutline() {}, showOutline() {} };
    },
  };
  env.context.window.ChineseCards.initRuToZh();
  assert.equal((docListeners.get("mouseup") || new Set()).size, 1);
  assert.equal((docListeners.get("touchend") || new Set()).size, 1);
  // Flip to another card or back side cleans up leaked listeners
  env.nodes["answer-results"] = makeNode("div");
  env.context.window.ChineseCards.initBack("ru-to-zh");
  assert.equal((docListeners.get("mouseup") || new Set()).size, 0);
  assert.equal((docListeners.get("touchend") || new Set()).size, 0);
}

// 16. M19: sessionStorage quota failure on new attempt does not return stale previous attempt on back side.
{
  const env = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: { "你": { strokes: ["a"] } } });
  const key = "chinese-ru::" + env.nodes["field-uid"].textContent + "::ru-to-zh";
  env.storage.set(key, JSON.stringify({
    direction: "ru-to-zh",
    checked: true,
    pinyinOk: true,
    writingOk: true,
    pinyinInput: "ni3",
  }));
  // Simulate QuotaExceededError on setItem while removeItem still works.
  env.context.sessionStorage.setItem = () => {
    throw new Error("QuotaExceededError");
  };
  env.nodes["pinyin-input"].value = "wo3";
  env.nodes["check-answer"].click();
  // Flip to back side: must see the NEW failed attempt ("wo3"), NOT the stale cached "ni3"!
  const resultsNode = makeNode("div");
  env.nodes["answer-results"] = resultsNode;
  env.context.window.ChineseCards.initBack("ru-to-zh");
  assert.ok(env.win.chineseCardsMemoryState[key]);
  assert.equal(JSON.parse(env.win.chineseCardsMemoryState[key]).pinyinOk, false);
  assert.equal(env.storage.has(key), false);
}

// 17. Clicking Check on a fully correct ru-to-zh attempt flips immediately; mobile Enter checks & focuses Check if wrong or flips if right.
{
  const env = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", hanziData: { "你": { strokes: ["a"] } } });
  env.writers[0].quizOptions.onComplete();
  env.nodes["pinyin-input"].value = "ni3";
  env.nodes["check-answer"].click();
  assert.equal(env.nodes["check-answer"].hidden, true);
  assert.equal(env.flips.length, 1);

  const mobileEnv = createRuToZhEnv({ hanzi: "你", pinyin: "ni3", mobile: true, hanziData: { "你": { strokes: ["a"] } } });
  mobileEnv.nodes["pinyin-input"].value = "wo3";
  mobileEnv.nodes["pinyin-input"].focus();
  const wrongEnter = new Event("keydown", { cancelable: true });
  Object.assign(wrongEnter, { key: "Enter" });
  mobileEnv.nodes["pinyin-input"].dispatchEvent(wrongEnter);
  assert.equal(wrongEnter.defaultPrevented, true);
  assert.equal(mobileEnv.flips.length, 0);
  assert.equal(mobileEnv.document.activeElement, mobileEnv.nodes["check-answer"]);

  // Now complete writing and fix pinyin -> mobile Enter flips immediately.
  mobileEnv.writers[0].quizOptions.onComplete();
  mobileEnv.nodes["pinyin-input"].value = "ni3";
  mobileEnv.nodes["pinyin-input"].focus();
  const rightEnter = new Event("keydown", { cancelable: true });
  Object.assign(rightEnter, { key: "Enter" });
  mobileEnv.nodes["pinyin-input"].dispatchEvent(rightEnter);
  assert.equal(mobileEnv.flips.length, 1);
  assert.equal(mobileEnv.flips[0].writingPerfect && mobileEnv.flips[0].pinyinOk, true);
}

console.log("card.js: ru-to-zh handwriting, hint, stroke hint, dark mode, race guards, draft check, back replay, audio F8 passed");
