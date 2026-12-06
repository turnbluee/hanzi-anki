(function () {
  "use strict";

  var TONE_MARKS = /[āáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜĀÁǍÀĒÉĚÈĪÍǏÌŌÓǑÒŪÚǓÙǕǗǙǛ]|[\u0300\u0301\u0304\u030c]/u;
  var PINYIN_PATTERN = /^[a-zv]+[0-4](?:r(?=$|'|[^aeiouv0-4]))?(?:'?[a-zv]+[0-4](?:r(?=$|'|[^aeiouv0-4]))?)*$/;
  var SYLLABLE_PATTERN = /([a-zv]+)([0-4])(r(?=$|'|[^aeiouv0-4]))?/g;
  var TRAILING_ERHUA_PATTERN = /([a-zv]+)([0-4])r(?=$|'|[^aeiouv0-4])/g;
  var TONE_VOWELS = {
    a: ["a", "ā", "á", "ǎ", "à"],
    e: ["e", "ē", "é", "ě", "è"],
    i: ["i", "ī", "í", "ǐ", "ì"],
    o: ["o", "ō", "ó", "ǒ", "ò"],
    u: ["u", "ū", "ú", "ǔ", "ù"],
    v: ["ü", "ǖ", "ǘ", "ǚ", "ǜ"]
  };
  var TONE_NASALS = {
    m: ["m", "m\u0304", "ḿ", "m\u030c", "m\u0300"],
    n: ["n", "n\u0304", "ń", "ň", "ǹ"]
  };
  var CJK_PATTERN = /[\u3007\u2e80-\u2e99\u2e9b-\u2ef3\u2f00-\u2fd5\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]|[\u{20000}-\u{2ee5f}]|[\u{2f800}-\u{2fa1f}]|[\u{30000}-\u{323af}]/u;
  // 1.0 is Hanzi Writer's default. 1.5 tolerates imprecise phone input
  // while still checking stroke order and direction.
  var HANDWRITING_LENIENCY = 1.5;
  var KEYBOARD_CODES = [
    "Backquote", "Digit1", "Digit2", "Digit3", "Digit4", "Digit5", "Digit6", "Digit7", "Digit8", "Digit9", "Digit0", "Minus", "Equal",
    "KeyQ", "KeyW", "KeyE", "KeyR", "KeyT", "KeyY", "KeyU", "KeyI", "KeyO", "KeyP", "BracketLeft", "BracketRight",
    "KeyA", "KeyS", "KeyD", "KeyF", "KeyG", "KeyH", "KeyJ", "KeyK", "KeyL", "Semicolon", "Quote", "Backslash",
    "KeyZ", "KeyX", "KeyC", "KeyV", "KeyB", "KeyN", "KeyM", "Comma", "Period", "Slash"
  ];
  var KEYBOARD_LAYOUTS = {
    en: ["`1234567890-=qwertyuiop[]asdfghjkl;'\\zxcvbnm,./", "~!@#$%^&*()_+QWERTYUIOP{}ASDFGHJKL:\"|ZXCVBNM<>?"],
    ru: ["ё1234567890-=йцукенгшщзхъфывапролджэ\\ячсмитьбю.", "Ё!\"№;%:?*()_+ЙЦУКЕНГШЩЗХЪФЫВАПРОЛДЖЭ/ЯЧСМИТЬБЮ,"]
  };

  function hasRootClass(name) {
    if (typeof document === "undefined") return false;
    var root = document.documentElement;
    var body = document.body;
    return Boolean(
      (root && root.classList && root.classList.contains(name)) ||
      (body && body.classList && body.classList.contains(name))
    );
  }

  function isAndroidCard() {
    var userAgent = (window.navigator && window.navigator.userAgent) || "";
    return /Android/i.test(userAgent) || hasRootClass("android");
  }

  function isMobileCard() {
    var nav = window.navigator || {};
    var userAgent = nav.userAgent || "";
    var isIpadOs = nav.platform === "MacIntel" && Number(nav.maxTouchPoints || 0) > 1;
    return /Android|iPhone|iPad|iPod/i.test(userAgent) || isIpadOs ||
      hasRootClass("android") || hasRootClass("mobile") ||
      hasRootClass("iphone") || hasRootClass("ipad");
  }

  function isMacCard() {
    if (isMobileCard()) return false;
    var nav = window.navigator || {};
    return /Mac/i.test(nav.platform || nav.userAgent || "") || hasRootClass("mac");
  }

  function prepareAnswerInput(id) {
    var input = document.getElementById(id);
    if (!input) return;
    // Только для Android WebView (Chromium ImeUtils): бывшее password-поле передаётся
    // в IME как TYPE_TEXT_VARIATION_VISIBLE_PASSWORD, скрывая подсказки для pinyin.
    // На iOS этот приём не нужен и может вызывать автозаполнение паролей.
    if (isAndroidCard()) input.type = "password";
    input.type = "text";
  }

  function blurActiveInputOnMobile() {
    if (!isMobileCard()) return;
    var active = document.activeElement;
    if (active && typeof active.blur === "function") active.blur();
  }

  function keyInLayout(event, layout) {
    if (event.defaultPrevented || event.isComposing || event.keyCode === 229 ||
        event.ctrlKey || event.metaKey || event.altKey || !event.key || event.key.length !== 1) return null;
    // Не подменяем уже допустимые символы pinyin на не-QWERTY раскладках (QWERTZ, AZERTY, Dvorak, Colemak).
    if (layout === "en") {
      if (/^[üÜ]$/.test(event.key)) return null;
      if (/^[a-zA-Z0-9':]$/.test(event.key)) return event.key;
    }
    var index = KEYBOARD_CODES.indexOf(event.code);
    var capsLock = event.getModifierState && event.getModifierState("CapsLock");
    if (index < 0) {
      // Некоторые WebView не передают code: преобразуем только буквы другой раскладки.
      var source = layout === "ru" ? "en" : "ru";
      var letter = event.key.toLowerCase();
      if (!/^[a-zа-яё]$/i.test(letter)) return null;
      index = KEYBOARD_LAYOUTS[source][0].indexOf(letter);
      if (index < 0) return null;
      if (!event.getModifierState) capsLock = Boolean(event.shiftKey) !== (event.key !== letter);
    }
    // На macOS стандартная русская раскладка (не PC) имеет иные позиции знаков препинания
    // (Backquote -> ]/[, Slash -> //?, Shift+4/5/6/7/8, Backslash): не подменяем их.
    if (layout === "ru" && isMacCard()) {
      if (event.code === "Backquote" && (event.key === "]" || event.key === "[")) return null;
      if (event.code === "Slash") return null;
    }
    var base = KEYBOARD_LAYOUTS[layout][0][index];
    if (base.toUpperCase() !== base.toLowerCase()) {
      return Boolean(event.shiftKey) !== Boolean(capsLock) ? base.toUpperCase() : base;
    }
    if (layout === "ru" && isMacCard()) {
      var enExpected = KEYBOARD_LAYOUTS.en[event.shiftKey ? 1 : 0][index];
      if (event.key !== enExpected) return null;
    }
    return KEYBOARD_LAYOUTS[layout][event.shiftKey ? 1 : 0][index];
  }

  function bindAnswerLayout(id, layout) {
    var input = document.getElementById(id);
    if (!input) return;
    if (input.chineseCardsLayoutHandler) {
      input.removeEventListener("keydown", input.chineseCardsLayoutHandler);
      delete input.chineseCardsLayoutHandler;
    }
    if (!layout || isMobileCard()) return;
    input.chineseCardsLayoutHandler = function (event) {
      if (input.disabled || input.readOnly) return;
      var value = keyInLayout(event, layout);
      if (value === null || value === event.key) return;
      event.preventDefault();
      event.stopPropagation();
      // insertText сохраняет родную историю отмены и заменяет выделение.
      if (document.execCommand && document.execCommand("insertText", false, value)) return;
      input.setRangeText(value, input.selectionStart, input.selectionEnd, "end");
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };
    input.addEventListener("keydown", input.chineseCardsLayoutHandler);
  }

  function text(id) {
    var node = document.getElementById(id);
    return node ? node.textContent.trim() : "";
  }

  function clearNode(node) {
    if (!node) return;
    if (typeof node.replaceChildren === "function") node.replaceChildren();
    else node.textContent = "";
  }

  function normalizePinyinPreservingSpaces(value) {
    var normalized = typeof value.normalize === "function" ? value.normalize("NFC") : value;
    return normalized.toLowerCase()
      .replace(/[’‘ʼ＇]/g, "'")
      .replace(/u:/g, "v")
      .replace(/ü/g, "v");
  }

  function normalizePinyin(value) {
    return normalizePinyinPreservingSpaces(value).replace(/\s+/g, "");
  }

  function markSyllable(syllable, tone) {
    var index = syllable.indexOf("a");
    if (index < 0) index = syllable.indexOf("e");
    if (index < 0) {
      var ou = syllable.indexOf("ou");
      if (ou >= 0) index = ou;
    }
    if (index < 0) {
      for (var i = syllable.length - 1; i >= 0; i -= 1) {
        if (TONE_VOWELS[syllable[i]]) {
          index = i;
          break;
        }
      }
    }
    if (index < 0) {
      for (var j = 0; j < syllable.length; j += 1) {
        if (TONE_NASALS[syllable[j]]) {
          var nasal = syllable[j];
          var markedNasal = (TONE_NASALS[nasal] && TONE_NASALS[nasal][tone]) || nasal;
          return (syllable.slice(0, j) + markedNasal + syllable.slice(j + 1)).replace(/v/g, "ü");
        }
      }
      return syllable.replace(/v/g, "ü");
    }
    var vowel = syllable[index];
    var marked = (TONE_VOWELS[vowel] && TONE_VOWELS[vowel][tone]) || vowel;
    return (syllable.slice(0, index) + marked + syllable.slice(index + 1)).replace(/v/g, "ü");
  }

  function canonicalizeErhua(value) {
    return value.replace(TRAILING_ERHUA_PATTERN, "$1r$2");
  }

  function numericPinyinToMarked(value) {
    var normalized = normalizePinyin(value);
    if (!PINYIN_PATTERN.test(normalized)) return value.trim();
    var parts = [];
    var position = 0;
    SYLLABLE_PATTERN.lastIndex = 0;
    var match;
    while ((match = SYLLABLE_PATTERN.exec(normalized)) !== null) {
      var sep = normalized.slice(position, match.index);
      var marked = markSyllable(match[1], Number(match[2])) + (match[3] || "");
      if (sep === "'" && parts.length) {
        parts[parts.length - 1] += "'" + marked;
      } else {
        parts.push(marked);
      }
      position = match.index + match[0].length;
    }
    return parts.length ? parts.join(" ") : value.trim();
  }

  function renderPinyinDisplay(node, rawPinyin, acceptedPinyin) {
    if (!node) return;
    var numeric = (rawPinyin || "").trim();
    var marked = numericPinyinToMarked(numeric);
    clearNode(node);
    if (!marked || marked === numeric) {
      node.textContent = numeric;
    } else {
      var markedNode = document.createElement("span");
      markedNode.className = "answer-pinyin-marked";
      markedNode.textContent = marked;
      var numericNode = document.createElement("span");
      numericNode.className = "answer-pinyin-numeric";
      numericNode.textContent = "· " + numeric;
      node.append(markedNode, numericNode);
    }
    if (acceptedPinyin && acceptedPinyin.trim()) {
      var extras = acceptedPinyin.split("|").map(function (item) { return item.trim(); }).filter(Boolean);
      if (extras.length) {
        var altNode = document.createElement("span");
        altNode.className = "answer-pinyin-numeric";
        altNode.textContent = " (также: " + extras.map(function (item) {
          var m = numericPinyinToMarked(item);
          return m && m !== item ? m + " · " + item : item;
        }).join(", ") + ")";
        node.append(altNode);
      }
    }
  }

  function checkPinyin(value, expected, accepted) {
    var decomposed = typeof value.normalize === "function" ? value.normalize("NFD") : value;
    if (TONE_MARKS.test(decomposed)) {
      return { ok: false, message: "Неправильно — требуется pinyin с номерами тонов, без диакритики." };
    }
    var spaced = normalizePinyinPreservingSpaces(value);
    var normalized = spaced.replace(/\s+/g, "");
    if (normalized.indexOf("5") !== -1) {
      return { ok: false, message: "Неправильно — тон 5 запрещён, нейтральный тон обозначается 0." };
    }
    // Канонизируем эризацию до удаления пробелов, чтобы 'zhe4r an1' не слилось в 'zhe4ran1'.
    var normalizedErhua = canonicalizeErhua(spaced).replace(/\s+/g, "");
    if (!PINYIN_PATTERN.test(normalizedErhua)) {
      return { ok: false, message: "Неправильно — каждый слог должен содержать номер тона 0–4." };
    }
    var actualClean = normalizedErhua.replace(/'/g, "");
    var candidates = [expected];
    if (accepted) {
      accepted.split("|").forEach(function (item) {
        if (item && item.trim()) candidates.push(item);
      });
    }
    var expectedList = candidates.map(function (item) {
      return canonicalizeErhua(normalizePinyinPreservingSpaces(item || "")).replace(/\s+/g, "").replace(/'/g, "");
    }).filter(Boolean);
    if (expectedList.indexOf(actualClean) !== -1) {
      return { ok: true, message: "Правильно" };
    }
    function syllablesWithoutTones(canonical) {
      var list = [];
      SYLLABLE_PATTERN.lastIndex = 0;
      var m;
      while ((m = SYLLABLE_PATTERN.exec(canonical)) !== null) {
        list.push(m[1]);
      }
      return list.join("|");
    }
    var actualSyllables = syllablesWithoutTones(actualClean);
    var syllablesMatch = expectedList.some(function (exp) {
      return actualSyllables === syllablesWithoutTones(exp);
    });
    if (syllablesMatch) {
      return { ok: false, message: "Неправильно — слоги верны, проверьте тоны." };
    }
    return { ok: false, message: "Неправильно" };
  }

  function normalizeRussian(value) {
    var composed = typeof value.normalize === "function" ? value.normalize("NFC") : value;
    return composed.trim().toLowerCase().replace(/ё/g, "е").replace(/\s+/g, " ");
  }

  function checkRussian(value, accepted, primary) {
    var normalized = normalizeRussian(value);
    var options = [];
    if (primary && primary.trim()) options.push(primary);
    if (accepted) {
      accepted.split("|").forEach(function (item) { options.push(item); });
    }
    var ok = options.some(function (option) {
      var clean = normalizeRussian(option);
      return Boolean(clean) && normalized === clean;
    });
    return { ok: ok, message: ok ? "Правильно" : "Неправильно" };
  }

  function getCourseId() {
    return text("field-course-id") || "chinese-ru";
  }

  function stateKey(uid, direction) {
    var courseId = getCourseId();
    if (courseId === "chinese-ru") {
      return "chinese-ru::" + uid + "::" + direction;
    }
    return "hc::" + JSON.stringify([courseId, uid, direction]);
  }

  function getMemoryStore() {
    if (!window.chineseCardsMemoryState) window.chineseCardsMemoryState = {};
    return window.chineseCardsMemoryState;
  }

  function saveState(key, state) {
    var serialized = JSON.stringify(state);
    getMemoryStore()[key] = serialized;
    try {
      if (typeof sessionStorage !== "undefined") {
        if (typeof sessionStorage.removeItem === "function") sessionStorage.removeItem(key);
        sessionStorage.setItem(key, serialized);
      }
    } catch (_) { /* storage can be disabled or full; memory store remains authoritative */ }
  }

  function loadState(key) {
    var mem = getMemoryStore();
    if (Object.prototype.hasOwnProperty.call(mem, key)) {
      try { return JSON.parse(mem[key] || "null"); } catch (_) { return null; }
    }
    try {
      return typeof sessionStorage !== "undefined"
        ? JSON.parse(sessionStorage.getItem(key) || "null")
        : null;
    } catch (_) {
      return null;
    }
  }

  function nextSessionId() {
    window.chineseCardsSessionId = (window.chineseCardsSessionId || 0) + 1;
    return window.chineseCardsSessionId;
  }

  function setStatus(id, label, result) {
    var node = document.getElementById(id);
    if (!node) return;
    node.textContent = label + ": " + result.message;
    node.className = "status " + (result.ok ? "status-ok" : "status-error");
  }

  function showPinyinInput() {
    prepareAnswerInput("pinyin-input");
    bindAnswerLayout("pinyin-input", "en");
  }

  function bindPress(element, handler) {
    if (!element) return;
    element.chineseCardsPressHandler = handler;
    if (element.chineseCardsPressBound) return;
    element.chineseCardsPressBound = true;
    var touchHandled = false;
    var touchTimer = null;
    var touchMoved = false;
    var startX = 0;
    var startY = 0;
    function suppressGhostClick() {
      touchHandled = true;
      if (touchTimer && typeof window.clearTimeout === "function") window.clearTimeout(touchTimer);
      if (typeof window.setTimeout === "function") {
        touchTimer = window.setTimeout(function () {
          touchHandled = false;
          touchTimer = null;
        }, 500);
      }
    }
    element.classList.add("tappable");
    element.addEventListener("touchstart", function (event) {
      touchMoved = false;
      var touch = event.touches && event.touches[0];
      if (touch) {
        startX = touch.clientX;
        startY = touch.clientY;
      }
    }, { passive: true });
    element.addEventListener("touchmove", function (event) {
      var touch = event.touches && event.touches[0];
      if (touch && (Math.abs(touch.clientX - startX) > 12 || Math.abs(touch.clientY - startY) > 12)) {
        touchMoved = true;
      }
    }, { passive: true });
    element.addEventListener("touchcancel", function () {
      touchMoved = true;
    }, { passive: true });
    element.addEventListener("touchend", function (event) {
      if (touchMoved) {
        suppressGhostClick();
        return;
      }
      suppressGhostClick();
      event.preventDefault();
      event.stopPropagation();
      element.chineseCardsPressHandler(event);
    }, { passive: false });
    element.addEventListener("click", function (event) {
      event.stopPropagation();
      if (!touchHandled) element.chineseCardsPressHandler(event);
    });
  }

  function unbindCheckEnter() {
    if (window.chineseCardsCheckEnter) {
      document.removeEventListener("keydown", window.chineseCardsCheckEnter, true);
      delete window.chineseCardsCheckEnter;
    }
  }

  function showAnkiAnswer() {
    try {
      if (typeof window.showAnswer === "function") {
        window.showAnswer();
        return true;
      }
      if (typeof window.pycmd === "function") {
        window.pycmd("ans");
        return true;
      }
    } catch (_) { /* ignore bridge failure and allow fallback */ }
    return false;
  }

  function focusCheckButton() {
    var button = document.getElementById("check-answer");
    if (!button || button.hidden || button.disabled) return;
    if (typeof button.focus === "function") button.focus();
    if (typeof button.scrollIntoView === "function") {
      try { button.scrollIntoView({ block: "nearest" }); } catch (_) { /* ignore */ }
    }
  }

  function bindMobileFieldEnter(input, onEnter) {
    if (!input) return;
    if (input.chineseCardsMobileEnterHandler) {
      input.removeEventListener("keydown", input.chineseCardsMobileEnterHandler);
      delete input.chineseCardsMobileEnterHandler;
    }
    if (!isMobileCard() || !onEnter) return;
    input.chineseCardsMobileEnterHandler = function (event) {
      if (event.defaultPrevented || event.repeat ||
          event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
      if (event.key !== "Enter" && event.keyCode !== 13) return;
      event.preventDefault();
      event.stopPropagation();
      onEnter();
    };
    input.addEventListener("keydown", input.chineseCardsMobileEnterHandler);
  }

  function bindAnswerFormSubmit(onMobileSubmit) {
    var form = document.getElementById("answer-form");
    if (!form) return;
    if (form.chineseCardsSubmitHandler) {
      form.removeEventListener("submit", form.chineseCardsSubmitHandler);
      delete form.chineseCardsSubmitHandler;
    }
    form.chineseCardsSubmitHandler = function (event) {
      event.preventDefault();
      if (isMobileCard() && onMobileSubmit) onMobileSubmit();
    };
    form.addEventListener("submit", form.chineseCardsSubmitHandler);
  }

  function bindCheckEnter(handleEnter) {
    unbindCheckEnter();
    if (isMobileCard()) return;
    window.chineseCardsCheckEnter = function (event) {
      if (event.key !== "Enter" || event.isComposing || event.keyCode === 229 ||
          event.altKey || event.ctrlKey || event.metaKey || event.shiftKey || event.defaultPrevented) return;
      var button = document.getElementById("check-answer");
      if (!button) {
        unbindCheckEnter();
        return;
      }
      var control = event.target && event.target.closest &&
        event.target.closest("button, a, textarea, select, [contenteditable]");
      if (control && control !== button) return;
      // Удержание Enter не должно повторять проверку или раскрывать ответ Anki.
      if (event.repeat) {
        event.preventDefault();
        event.stopImmediatePropagation();
        return;
      }
      if (button.disabled || (button.hidden && !handleEnter)) return;
      if (handleEnter) {
        // Если мост Anki недоступен (например, AnkiWeb), возвращаем false,
        // чтобы не блокировать штатный Enter самого браузерного клиента.
        if (handleEnter() === false) return;
        event.preventDefault();
        event.stopImmediatePropagation();
      } else {
        event.preventDefault();
        event.stopImmediatePropagation();
        button.click();
      }
    };
    document.addEventListener("keydown", window.chineseCardsCheckEnter, true);
  }

  function unbindPronunciationKey() {
    if (window.chineseCardsAudioKey) {
      document.removeEventListener("keydown", window.chineseCardsAudioKey, true);
      delete window.chineseCardsAudioKey;
    }
  }

  function stopActiveAudio() {
    var active = window.chineseCardsActiveAudio;
    if (active) {
      try { active.pause(); } catch (_) { /* ignore */ }
      try { active.currentTime = 0; } catch (_) { /* ignore */ }
      window.chineseCardsActiveAudio = null;
    }
  }

  function playPronunciation(audio) {
    if (!audio) return;
    if (window.chineseCardsActiveAudio && window.chineseCardsActiveAudio !== audio) {
      stopActiveAudio();
    }
    window.chineseCardsActiveAudio = audio;
    audio.pause();
    try { audio.currentTime = 0; } catch (_) { /* metadata may not be loaded yet */ }
    var playing = audio.play();
    if (playing && typeof playing.catch === "function") {
      playing.catch(function () { /* Anki handles unavailable media separately */ });
    }
  }

  function initPronunciationAudio() {
    unbindPronunciationKey();
    Array.prototype.forEach.call(document.querySelectorAll(".pronunciation-play"), function (button) {
      bindPress(button, function () {
        playPronunciation(button.parentNode.querySelector("audio"));
      });
    });
    var button = document.querySelector(".pronunciation-play");
    if (isMobileCard() || !button) return;
    button.title = "Воспроизвести произношение (F8)";
    button.setAttribute("aria-keyshortcuts", "F8");
    window.chineseCardsAudioKey = function (event) {
      if (event.key !== "F8" || event.isComposing || event.keyCode === 229 || event.defaultPrevented ||
          event.ctrlKey || event.altKey || event.metaKey || event.shiftKey) return;
      var currentButton = document.querySelector(".answer-side .pronunciation-play");
      if (!currentButton) {
        if (!document.querySelector(".answer-side")) unbindPronunciationKey();
        return;
      }
      if (currentButton.hidden || currentButton.disabled) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!event.repeat) playPronunciation(currentButton.parentNode.querySelector("audio"));
    };
    document.addEventListener("keydown", window.chineseCardsAudioKey, true);
  }

  function unbindWritersResize() {
    if (window.chineseCardsWritersResize) {
      window.removeEventListener("resize", window.chineseCardsWritersResize);
      window.removeEventListener("orientationchange", window.chineseCardsWritersResize);
      delete window.chineseCardsWritersResize;
    }
    if (window.chineseCardsWritersObserver) {
      try { window.chineseCardsWritersObserver.disconnect(); } catch (_) { /* ignore */ }
      delete window.chineseCardsWritersObserver;
    }
  }

  function createTrackedWriter(writerLib, square, char, options) {
    var tracked = [];
    var origAdd = document && typeof document.addEventListener === "function"
      ? document.addEventListener
      : null;
    if (origAdd) {
      document.addEventListener = function (type, listener, opts) {
        if (type === "mouseup" || type === "touchend") {
          tracked.push({ type: type, listener: listener, opts: opts });
        }
        return origAdd.apply(document, arguments);
      };
    }
    try {
      var writer = writerLib.create(square, char, options);
      writer.chineseCardsDocListeners = tracked;
      return writer;
    } finally {
      if (origAdd) document.addEventListener = origAdd;
    }
  }

  function cleanupActiveWriters() {
    var active = window.chineseCardsActiveWriters;
    if (Array.isArray(active)) {
      active.forEach(function (writer) {
        try { writer.pauseAnimation(); } catch (_) { /* ignore */ }
        try { writer.cancelQuiz(); } catch (_) { /* ignore */ }
        if (
          Array.isArray(writer.chineseCardsDocListeners) &&
          document &&
          typeof document.removeEventListener === "function"
        ) {
          writer.chineseCardsDocListeners.forEach(function (item) {
            try { document.removeEventListener(item.type, item.listener, item.opts); } catch (_) { /* ignore */ }
          });
          writer.chineseCardsDocListeners = [];
        }
      });
    }
    window.chineseCardsActiveWriters = [];
  }

  function getMediaRef(id) {
    var node = document.getElementById(id);
    if (!node || typeof node.getAttribute !== "function") return "";
    return node.getAttribute("data-src") || node.getAttribute("src") || "";
  }

  function loadScriptOnce(src, cacheKey, isReady, onReady, onError) {
    if (isReady() && (!src || window[cacheKey] === src)) {
      onReady();
      return;
    }
    if (!src) {
      onReady();
      return;
    }
    var queues = window.chineseCardsScriptQueues;
    if (!queues) {
      queues = {};
      window.chineseCardsScriptQueues = queues;
    }
    if (queues[src]) {
      queues[src].push({ onReady: onReady, onError: onError });
      return;
    }
    queues[src] = [{ onReady: onReady, onError: onError }];
    var script = document.createElement("script");
    script.src = src;
    script.onload = function () {
      window[cacheKey] = src;
      var pending = queues[src] || [];
      delete queues[src];
      pending.forEach(function (item) { item.onReady(); });
    };
    script.onerror = function () {
      if (script.parentNode && typeof script.parentNode.removeChild === "function") {
        script.parentNode.removeChild(script);
      }
      var pending = queues[src] || [];
      delete queues[src];
      pending.forEach(function (item) { if (item.onError) item.onError(); });
    };
    var parent = document.head || document.body || document.documentElement;
    if (parent && typeof parent.appendChild === "function") {
      parent.appendChild(script);
    } else {
      delete queues[src];
      onReady();
    }
  }

  function getHanziDataStore() {
    var dataSrc = getMediaRef("field-hanzi-data");
    if (dataSrc && window.HANZI_DATA_BY_SRC && window.HANZI_DATA_BY_SRC[dataSrc]) {
      return window.HANZI_DATA_BY_SRC[dataSrc];
    }
    if (!dataSrc || window.HANZI_DATA_SRC === dataSrc) {
      return window.HANZI_DATA || null;
    }
    return null;
  }

  function ensureHanziData(session, onReady, onError) {
    var dataSrc = getMediaRef("field-hanzi-data");
    if (getHanziDataStore()) {
      if (session === window.chineseCardsSessionId) onReady();
      return;
    }
    loadScriptOnce(
      dataSrc,
      "HANZI_DATA_SRC",
      function () { return Boolean(getHanziDataStore()); },
      function () { if (session === window.chineseCardsSessionId) onReady(); },
      function () { if (session === window.chineseCardsSessionId && onError) onError(dataSrc); }
    );
  }

  function getHanziWriterLib() {
    if (typeof window.HanziWriter !== "undefined") return window.HanziWriter;
    if (typeof HanziWriter !== "undefined") return HanziWriter;
    return null;
  }

  function ensureHanziWriterLib(session, onReady, onError) {
    if (getHanziWriterLib()) {
      if (session === window.chineseCardsSessionId) onReady();
      return;
    }
    var writerSrc = getMediaRef("field-hanzi-writer");
    loadScriptOnce(
      writerSrc,
      "HANZI_WRITER_SRC",
      function () { return Boolean(getHanziWriterLib()); },
      function () { if (session === window.chineseCardsSessionId) onReady(); },
      function () { if (session === window.chineseCardsSessionId && onError) onError(writerSrc); }
    );
  }

  function hanziWriterColors(element) {
    var defaults = {
      strokeColor: "#2c2f36",
      drawingColor: "#111318",
      outlineColor: "#d0d4dc",
      highlightColor: "#315ea8"
    };
    if (typeof window.getComputedStyle !== "function") return defaults;
    var target = element || document.body || document.documentElement;
    if (!target) return defaults;
    var style = window.getComputedStyle(target);
    function readVar(name, fallback) {
      var val = style && typeof style.getPropertyValue === "function" ? style.getPropertyValue(name).trim() : "";
      return val || fallback;
    }
    return {
      strokeColor: readVar("--hw-stroke", defaults.strokeColor),
      drawingColor: readVar("--hw-drawing", defaults.drawingColor),
      outlineColor: readVar("--hw-outline", defaults.outlineColor),
      highlightColor: readVar("--hw-highlight", defaults.highlightColor)
    };
  }

  function formatWritingStatus(complete, totalMistakes, hintUsed) {
    var perfect = complete && totalMistakes === 0;
    var message = perfect
      ? "Правильно (0 ошибок)"
      : (complete ? "Есть ошибки (" + totalMistakes + ")" : "Не все иероглифы завершены (ошибок: " + totalMistakes + ")");
    if (hintUsed) return { ok: false, message: message + ", с подсказкой" };
    return { ok: perfect, message: message };
  }

  function initRuToZh() {
    var session = nextSessionId();
    stopActiveAudio();
    unbindPronunciationKey();
    unbindWritersResize();
    cleanupActiveWriters();
    var uid = text("field-uid");
    var expectedHanzi = text("field-hanzi");
    var explicitWritingTarget = text("field-writing-target");
    var expectedPinyin = text("field-pinyin");
    var acceptedPinyin = text("field-pinyin-accepted");
    var key = stateKey(uid, "ru-to-zh");
    var writers = [];
    var squares = [];
    var lastSizes = [];
    var completed = [];
    var nextStroke = [];
    var totalMistakes = 0;
    var run = 0;
    var hintShown = false;
    var writingHintUsed = false;
    var pinyinHintUsed = false;
    var writingCorrect = false;
    var pinyinCorrect = false;
    var answerRequested = false;
    var lastChecked = null;
    showPinyinInput();

    function saveDraft() {
      var pinyinNode = document.getElementById("pinyin-input");
      var pinyinValue = pinyinNode ? pinyinNode.value : "";
      var drawnAny = nextStroke.some(function (n) { return n > 0; }) || totalMistakes > 0 || completed.some(Boolean);
      var hasAttempt = Boolean(pinyinValue.trim() || drawnAny || writingHintUsed || pinyinHintUsed);
      saveState(key, {
        direction: "ru-to-zh",
        checked: false,
        draft: true,
        hasAttempt: hasAttempt,
        pinyinInput: pinyinValue,
        writingComplete: completed.length > 0 && completed.every(Boolean),
        totalMistakes: totalMistakes,
        writingHintUsed: writingHintUsed,
        pinyinHintUsed: pinyinHintUsed,
        hintUsed: writingHintUsed || pinyinHintUsed
      });
    }

    function showCheckButton() {
      var btn = document.getElementById("check-answer");
      if (btn) btn.hidden = false;
    }

    saveDraft();

    var pinyinInput = document.getElementById("pinyin-input");
    if (pinyinInput) {
      if (pinyinInput.chineseCardsInputHandler) {
        pinyinInput.removeEventListener("input", pinyinInput.chineseCardsInputHandler);
      }
      pinyinInput.chineseCardsInputHandler = function () {
        showCheckButton();
        saveDraft();
      };
      pinyinInput.addEventListener("input", pinyinInput.chineseCardsInputHandler);
    }

    var writerQuizStarters = [];

    // With the hint on, each square plays the stroke order and keeps the outline for tracing.
    function resetWriters(animate) {
      var host = document.getElementById("writers");
      if (!host) return;
      run += 1;
      var thisRun = run;
      cleanupActiveWriters();
      writers = [];
      writerQuizStarters = [];
      squares = [];
      lastSizes = [];
      completed = [];
      nextStroke = [];
      totalMistakes = 0;
      clearNode(host);
      document.getElementById("writing-status").textContent = "";
      document.getElementById("writing-status").className = "status";
      showCheckButton();

      // Если задан явный WritingTarget — пишем ровно его; иначе (совместимость со старыми
      // шаблонами МФТИ) берём основную форму до «/».
      var writingTarget = explicitWritingTarget || expectedHanzi.split("/")[0];
      var chars = Array.from(writingTarget).filter(function (char) { return CJK_PATTERN.test(char); });
      if (!chars.length) {
        var warning = document.createElement("p");
        warning.className = "status status-error";
        warning.textContent = "В Hanzi нет поддерживаемых китайских иероглифов.";
        host.appendChild(warning);
        return;
      }
      var dataStore = getHanziDataStore();
      var missingChars = chars.filter(function (char) { return !dataStore || !dataStore[char]; });
      if (missingChars.length) {
        setStatus("writing-status", "Написание", {
          ok: false,
          message: "Не загружены данные прописи для: " + missingChars.join(" ") + ". Переимпортируйте колоду."
        });
        return;
      }
      var writerLib = getHanziWriterLib();
      if (!writerLib) {
        setStatus("writing-status", "Написание", {
          ok: false,
          message: "Не загружена библиотека прописи. Переимпортируйте колоду."
        });
        return;
      }
      var colors = hanziWriterColors(host);
      chars.forEach(function (char, index) {
        var square = document.createElement("div");
        square.className = "writer-square";
        square.setAttribute("aria-label", "Поле для иероглифа " + (index + 1));
        host.appendChild(square);
        squares.push(square);
        completed[index] = false;
        nextStroke[index] = 0;
        var size = square.clientWidth || 160;
        lastSizes.push(size);
        var writer = createTrackedWriter(writerLib, square, char, {
          width: size,
          height: size,
          padding: 8,
          showCharacter: false,
          showOutline: hintShown,
          strokeColor: colors.strokeColor,
          drawingColor: colors.drawingColor,
          outlineColor: colors.outlineColor,
          highlightColor: colors.highlightColor,
          delayBetweenStrokes: 300,
          charDataLoader: function (requestedChar) {
            return dataStore[requestedChar];
          }
        });
        writers.push(writer);
        window.chineseCardsActiveWriters.push(writer);
        function startQuiz() {
          if (session === window.chineseCardsSessionId && run === thisRun) writer.quiz(quizOptions);
        }
        writerQuizStarters.push(startQuiz);
        var quizOptions = {
          showCharacter: false,
          showOutline: hintShown,
          showHintAfterMisses: false,
          acceptBackwardsStrokes: false,
          highlightOnComplete: false,
          leniency: HANDWRITING_LENIENCY,
          onCorrectStroke: function () {
            if (session !== window.chineseCardsSessionId || run !== thisRun) return;
            nextStroke[index] += 1;
            showCheckButton();
            saveDraft();
          },
          onMistake: function () {
            if (session !== window.chineseCardsSessionId || run !== thisRun) return;
            totalMistakes += 1;
            showCheckButton();
            saveDraft();
          },
          onComplete: function () {
            if (session !== window.chineseCardsSessionId || run !== thisRun) return;
            completed[index] = true;
            showCheckButton();
            saveDraft();
          }
        };
        if (animate) writer.animateCharacter({ onComplete: startQuiz });
        else startQuiz();
      });
      saveDraft();
      if (typeof window.requestAnimationFrame === "function") {
        window.requestAnimationFrame(function () {
          if (session === window.chineseCardsSessionId && run === thisRun && window.chineseCardsWritersResize) {
            window.chineseCardsWritersResize();
          }
        });
      }
    }

    if (typeof window.addEventListener === "function") {
      window.chineseCardsWritersResize = function () {
        if (session !== window.chineseCardsSessionId || !document.getElementById("writers")) {
          unbindWritersResize();
          return;
        }
        writers.forEach(function (writer, index) {
          var size = squares[index] && squares[index].clientWidth;
          if (size && size !== lastSizes[index] && typeof writer.updateDimensions === "function") {
            lastSizes[index] = size;
            writer.updateDimensions({ width: size, height: size });
          }
        });
      };
      window.addEventListener("resize", window.chineseCardsWritersResize);
      window.addEventListener("orientationchange", window.chineseCardsWritersResize);
      var writersHost = document.getElementById("writers");
      if (typeof window.ResizeObserver === "function" && writersHost) {
        try {
          window.chineseCardsWritersObserver = new window.ResizeObserver(function () {
            if (window.chineseCardsWritersResize) window.chineseCardsWritersResize();
          });
          window.chineseCardsWritersObserver.observe(writersHost);
        } catch (_) { /* ignore observer errors in restricted WebViews */ }
      }
    }

    function currentSnapshot() {
      return {
        run: run,
        completedMask: completed.join(","),
        strokeMask: nextStroke.join(","),
        totalMistakes: totalMistakes,
        pinyinInput: document.getElementById("pinyin-input").value,
        writingHintUsed: writingHintUsed,
        pinyinHintUsed: pinyinHintUsed
      };
    }

    function sameSnapshot(left, right) {
      return Boolean(
        left && right &&
        left.run === right.run &&
        left.completedMask === right.completedMask &&
        left.strokeMask === right.strokeMask &&
        left.totalMistakes === right.totalMistakes &&
        left.pinyinInput === right.pinyinInput &&
        left.writingHintUsed === right.writingHintUsed &&
        left.pinyinHintUsed === right.pinyinHintUsed
      );
    }

    var dataReady = false;
    var dataLoading = false;
    function requestWriters(animate) {
      if (dataReady) {
        resetWriters(animate);
        return;
      }
      if (dataLoading) return;
      dataLoading = true;
      ensureHanziData(
        session,
        function () {
          dataLoading = false;
          dataReady = true;
          resetWriters(hintShown);
        },
        function (dataSrc) {
          dataLoading = false;
          setStatus("writing-status", "Написание", {
            ok: false,
            message: "Не удалось загрузить данные прописи (" + dataSrc + "). Переимпортируйте колоду."
          });
        }
      );
    }

    bindPress(document.getElementById("retry-writing"), function () {
      blurActiveInputOnMobile();
      requestWriters(false);
    });
    bindPress(document.getElementById("hint-stroke"), function () {
      blurActiveInputOnMobile();
      var targetIndex = completed.indexOf(false);
      if (targetIndex < 0 || !writers[targetIndex]) return;
      writingHintUsed = true;
      showCheckButton();
      if (typeof writers[targetIndex].highlightStroke === "function") {
        writers[targetIndex].highlightStroke(nextStroke[targetIndex] || 0);
      }
      saveDraft();
    });
    bindPress(document.getElementById("show-hint"), function () {
      blurActiveInputOnMobile();
      hintShown = !hintShown;
      writingHintUsed = true;
      pinyinHintUsed = true;
      var hint = document.getElementById("hint");
      renderPinyinDisplay(hint, expectedPinyin, acceptedPinyin);
      hint.hidden = !hintShown;
      document.getElementById("show-hint").textContent = hintShown ? "Скрыть подсказку" : "Подсказка";
      var canToggleOutline = writers.length > 0 && writers.every(function (w) {
        return typeof w.showOutline === "function" && typeof w.hideOutline === "function";
      });
      var hasProgress = completed.some(Boolean) || nextStroke.some(function (n) { return n > 0; });
      if (canToggleOutline && (!hintShown || hasProgress)) {
        writers.forEach(function (w, idx) {
          if (hintShown) {
            w.showOutline();
            if (!completed[idx] && (nextStroke[idx] || 0) === 0 && typeof w.animateCharacter === "function") {
              w.animateCharacter({ onComplete: writerQuizStarters[idx] });
            }
          } else {
            w.hideOutline();
          }
        });
        showCheckButton();
        saveDraft();
      } else {
        requestWriters(hintShown);
      }
    });
    bindPress(document.getElementById("check-answer"), function () {
      blurActiveInputOnMobile();
      var complete = completed.length > 0 && completed.every(Boolean);
      var writing = formatWritingStatus(complete, totalMistakes, writingHintUsed);
      var pinyinValue = document.getElementById("pinyin-input").value;
      var pinyin = checkPinyin(pinyinValue, expectedPinyin, acceptedPinyin);
      if (pinyinHintUsed) {
        pinyin = { ok: false, message: pinyin.message + ", с подсказкой" };
      }
      writingCorrect = writing.ok;
      pinyinCorrect = pinyin.ok;
      lastChecked = currentSnapshot();
      setStatus("writing-status", "Написание", writing);
      setStatus("pinyin-status", "Pinyin", pinyin);
      document.getElementById("check-answer").hidden = writing.ok && pinyin.ok;
      saveState(key, {
        direction: "ru-to-zh",
        checked: true,
        pinyinInput: pinyinValue,
        pinyinOk: pinyin.ok,
        writingComplete: complete,
        writingPerfect: writing.ok,
        totalMistakes: totalMistakes,
        writingHintUsed: writingHintUsed,
        pinyinHintUsed: pinyinHintUsed,
        hintUsed: writingHintUsed || pinyinHintUsed
      });
      if (writing.ok && pinyin.ok && !answerRequested) {
        answerRequested = showAnkiAnswer();
      }
    });
    function submitMobilePinyin() {
      if (answerRequested) return;
      document.getElementById("check-answer").click();
      if (!(writingCorrect && pinyinCorrect)) {
        focusCheckButton();
      }
    }
    if (pinyinInput && typeof pinyinInput.setAttribute === "function" &&
        (!pinyinInput.getAttribute || !pinyinInput.getAttribute("enterkeyhint"))) {
      pinyinInput.setAttribute("enterkeyhint", "done");
    }
    bindMobileFieldEnter(pinyinInput, submitMobilePinyin);
    bindAnswerFormSubmit(submitMobilePinyin);
    requestWriters(false);
    bindCheckEnter(function () {
      if (answerRequested) return true;
      if (sameSnapshot(lastChecked, currentSnapshot())) {
        var flipped = showAnkiAnswer();
        if (flipped) answerRequested = true;
        return flipped;
      }
      document.getElementById("check-answer").click();
      if (writingCorrect && pinyinCorrect) {
        if (!answerRequested) answerRequested = showAnkiAnswer();
      } else if (!pinyinCorrect) {
        document.getElementById("pinyin-input").focus();
      }
      return true;
    });
  }

  function initHanziComparison() {
    var comparison = document.querySelector(".hanzi-comparison");
    if (comparison) {
      var hanzi = comparison.querySelector(".hanzi-standard").textContent.trim();
      var visualWidth = Array.from(hanzi).reduce(function (total, char) {
        return total + (/[\s/]/.test(char) ? 0.45 : 1);
      }, 0);
      comparison.style.setProperty("--hanzi-columns", 2 * visualWidth + 1.5);
    }
  }

  function initZhToRu() {
    nextSessionId();
    stopActiveAudio();
    unbindPronunciationKey();
    unbindWritersResize();
    cleanupActiveWriters();
    initHanziComparison();
    var uid = text("field-uid");
    var key = stateKey(uid, "zh-to-ru");
    var expectedPinyin = text("field-pinyin");
    var acceptedPinyin = text("field-pinyin-accepted");
    var primaryRussian = text("field-russian");
    var acceptedRussian = text("field-russian-accepted");
    var russianCorrect = false;
    var pinyinCorrect = false;
    var answerRequested = false;
    var lastChecked = null;
    var hasLatinAccepted = /[a-z]/i.test(acceptedRussian + "|" + primaryRussian);
    var russianInput = document.getElementById("russian-input");
    var pinyinInput = document.getElementById("pinyin-input");

    function saveDraft() {
      var ru = russianInput ? russianInput.value : "";
      var py = pinyinInput ? pinyinInput.value : "";
      saveState(key, {
        direction: "zh-to-ru",
        checked: false,
        draft: true,
        hasAttempt: Boolean(ru.trim() || py.trim()),
        russianInput: ru,
        pinyinInput: py
      });
    }

    saveDraft();
    showPinyinInput();
    bindAnswerLayout("russian-input", hasLatinAccepted ? null : "ru");
    if (hasLatinAccepted && russianInput && !isMobileCard()) {
      russianInput.placeholder = "Системная раскладка (RU/EN)";
    }
    function onFieldEdit() {
      var btn = document.getElementById("check-answer");
      if (btn) btn.hidden = false;
      saveDraft();
    }
    function bindFieldEdit(node) {
      if (!node) return;
      if (node.chineseCardsInputHandler) {
        node.removeEventListener("input", node.chineseCardsInputHandler);
      }
      node.chineseCardsInputHandler = onFieldEdit;
      node.addEventListener("input", node.chineseCardsInputHandler);
    }
    bindFieldEdit(russianInput);
    bindFieldEdit(pinyinInput);

    bindPress(document.getElementById("check-answer"), function () {
      blurActiveInputOnMobile();
      var russianValue = russianInput.value;
      var pinyinValue = pinyinInput.value;
      var russian = checkRussian(russianValue, acceptedRussian, primaryRussian);
      var pinyin = checkPinyin(pinyinValue, expectedPinyin, acceptedPinyin);
      russianCorrect = russian.ok;
      pinyinCorrect = pinyin.ok;
      lastChecked = { russianInput: russianValue, pinyinInput: pinyinValue };
      setStatus("russian-status", "Перевод", russian);
      setStatus("pinyin-status", "Pinyin", pinyin);
      saveState(key, {
        direction: "zh-to-ru",
        checked: true,
        russianInput: russianValue,
        russianOk: russian.ok,
        pinyinInput: pinyinValue,
        pinyinOk: pinyin.ok
      });
      document.getElementById("check-answer").hidden = russian.ok && pinyin.ok;
      if (russian.ok && pinyin.ok && !answerRequested) {
        answerRequested = showAnkiAnswer();
      }
    });
    function focusPinyinFromRussian() {
      if (pinyinInput && typeof pinyinInput.focus === "function") pinyinInput.focus();
    }
    function submitMobilePinyin() {
      if (answerRequested) return;
      document.getElementById("check-answer").click();
      if (!(russianCorrect && pinyinCorrect)) {
        focusCheckButton();
      }
    }
    if (russianInput && typeof russianInput.setAttribute === "function" &&
        (!russianInput.getAttribute || !russianInput.getAttribute("enterkeyhint"))) {
      russianInput.setAttribute("enterkeyhint", "next");
    }
    if (pinyinInput && typeof pinyinInput.setAttribute === "function" &&
        (!pinyinInput.getAttribute || !pinyinInput.getAttribute("enterkeyhint"))) {
      pinyinInput.setAttribute("enterkeyhint", "done");
    }
    bindMobileFieldEnter(russianInput, focusPinyinFromRussian);
    bindMobileFieldEnter(pinyinInput, submitMobilePinyin);
    bindAnswerFormSubmit(function () {
      if (document.activeElement === russianInput) {
        focusPinyinFromRussian();
      } else {
        submitMobilePinyin();
      }
    });
    bindCheckEnter(function () {
      if (answerRequested) return true;
      var russianValue = russianInput.value;
      var pinyinValue = pinyinInput.value;
      // Открываем оборот только для той пары ответов, которую уже проверили.
      if (lastChecked && lastChecked.russianInput === russianValue && lastChecked.pinyinInput === pinyinValue) {
        var flipped = showAnkiAnswer();
        if (flipped) answerRequested = true;
        return flipped;
      }
      document.getElementById("check-answer").click();
      if (russianCorrect && pinyinCorrect) {
        if (!answerRequested) answerRequested = showAnkiAnswer();
      } else {
        document.getElementById(russianCorrect ? "pinyin-input" : "russian-input").focus();
      }
      return true;
    });
    if (!isMobileCard() && russianInput) {
      russianInput.focus({ preventScroll: true });
    }
  }

  function initBackStrokeReplay(session) {
    var button = document.getElementById("replay-strokes");
    var host = document.getElementById("back-writers");
    if (!button || !host) return;
    var explicitTarget = text("field-writing-target");
    var standard = document.querySelector(".answer-side .hanzi-standard");
    var hanziText = standard ? standard.textContent.trim() : "";
    var sourceText = (explicitTarget && explicitTarget !== "-" ? explicitTarget : "") + hanziText;
    var chars = [];
    Array.from(sourceText).forEach(function (char) {
      if (CJK_PATTERN.test(char) && chars.indexOf(char) === -1) chars.push(char);
    });
    if (!chars.length) {
      button.hidden = true;
      return;
    }
    var preloadedStore = getHanziDataStore();
    if (preloadedStore && !chars.some(function (char) { return Boolean(preloadedStore[char]); })) {
      button.hidden = true;
      return;
    }
    var visible = false;
    var requestToken = 0;
    function stopBackWriters() {
      cleanupActiveWriters();
      clearNode(host);
    }

    function renderAndAnimate(token) {
      if (session !== window.chineseCardsSessionId || !visible || token !== requestToken) return;
      stopBackWriters();
      var writerLib = getHanziWriterLib();
      var dataStore = getHanziDataStore();
      var available = dataStore ? chars.filter(function (char) { return Boolean(dataStore[char]); }) : [];
      if (!writerLib || !available.length) {
        var err = document.createElement("p");
        err.className = "status status-error";
        err.textContent = "Данные прописи недоступны.";
        host.appendChild(err);
        return;
      }
      var colors = hanziWriterColors(host);
      available.forEach(function (char) {
        var square = document.createElement("div");
        square.className = "writer-square writer-square-compact";
        square.setAttribute("aria-label", "Анимация черт: " + char);
        square.title = "Нажмите, чтобы повторить анимацию";
        host.appendChild(square);
        var writer = createTrackedWriter(writerLib, square, char, {
          width: 112,
          height: 112,
          padding: 6,
          showCharacter: false,
          showOutline: true,
          strokeColor: colors.strokeColor,
          outlineColor: colors.outlineColor,
          highlightColor: colors.highlightColor,
          delayBetweenStrokes: 260,
          charDataLoader: function (requestedChar) {
            return dataStore[requestedChar];
          }
        });
        window.chineseCardsActiveWriters.push(writer);
        writer.animateCharacter();
        bindPress(square, function () {
          try { writer.pauseAnimation(); } catch (_) { /* ignore */ }
          writer.animateCharacter();
        });
      });
    }

    bindPress(button, function () {
      requestToken += 1;
      var token = requestToken;
      visible = !visible;
      host.hidden = !visible;
      button.textContent = visible ? "Скрыть порядок черт" : "Порядок черт";
      if (!visible) {
        stopBackWriters();
        return;
      }
      function showError() {
        if (session !== window.chineseCardsSessionId || !visible || token !== requestToken) return;
        stopBackWriters();
        var err = document.createElement("p");
        err.className = "status status-error";
        err.textContent = "Не удалось загрузить анимацию черт.";
        host.appendChild(err);
      }
      ensureHanziWriterLib(session, function () {
        if (session !== window.chineseCardsSessionId || !visible || token !== requestToken) return;
        ensureHanziData(session, function () { renderAndAnimate(token); }, showError);
      }, showError);
    });
  }

  function initBack(direction) {
    var session = nextSessionId();
    stopActiveAudio();
    unbindCheckEnter();
    unbindWritersResize();
    cleanupActiveWriters();
    initHanziComparison();
    var answerPinyin = document.querySelector(".answer-side .answer-pinyin");
    var acceptedPinyin = text("field-pinyin-accepted");
    if (answerPinyin) {
      var rawPinyin = text("field-pinyin") || answerPinyin.textContent.trim();
      renderPinyinDisplay(answerPinyin, rawPinyin, acceptedPinyin);
    }
    initPronunciationAudio();
    initBackStrokeReplay(session);
    var state = loadState(stateKey(text("field-uid"), direction));
    var host = document.getElementById("answer-results");
    if (!host) return;
    clearNode(host);

    var isAutoDraft = Boolean(state && !state.checked && state.draft && state.hasAttempt);
    if (!state || (!state.checked && !isAutoDraft)) {
      host.textContent = "Сохранённые ответы для этой попытки недоступны.";
      return;
    }

    var displayState = state;
    if (isAutoDraft) {
      var expectedPinyin = text("field-pinyin");
      var pyRes = expectedPinyin ? checkPinyin(state.pinyinInput || "", expectedPinyin, acceptedPinyin) : { ok: false };
      if (direction === "ru-to-zh") {
        var wrHint = Boolean(state.writingHintUsed !== undefined ? state.writingHintUsed : state.hintUsed);
        var pyHint = Boolean(state.pinyinHintUsed !== undefined ? state.pinyinHintUsed : state.hintUsed);
        var wrRes = formatWritingStatus(Boolean(state.writingComplete), Number(state.totalMistakes || 0), wrHint);
        displayState = {
          writingComplete: Boolean(state.writingComplete),
          writingPerfect: wrRes.ok,
          totalMistakes: Number(state.totalMistakes || 0),
          writingHintUsed: wrHint,
          pinyinHintUsed: pyHint,
          hintUsed: wrHint || pyHint,
          pinyinInput: state.pinyinInput || "",
          pinyinOk: pyHint ? false : pyRes.ok
        };
      } else {
        var primaryRussian = text("field-russian");
        var acceptedRussian = text("field-russian-accepted");
        var ruRes = (acceptedRussian || primaryRussian) ? checkRussian(state.russianInput || "", acceptedRussian, primaryRussian) : { ok: false };
        displayState = {
          russianInput: state.russianInput || "",
          russianOk: ruRes.ok,
          pinyinInput: state.pinyinInput || "",
          pinyinOk: pyRes.ok
        };
      }
    }

    function formatEntered(value) {
      return value && value.trim() ? value : "(пусто)";
    }

    function row(label, value, ok) {
      var wrapper = document.createElement("div");
      wrapper.className = "answer-row";
      var valueNode = document.createElement("span");
      valueNode.textContent = label + ": " + formatEntered(value);
      var resultNode = document.createElement("span");
      resultNode.className = ok ? "status-ok" : "status-error";
      resultNode.textContent = ok ? "правильно" : "неправильно";
      wrapper.append(valueNode, resultNode);
      host.appendChild(wrapper);
    }
    if (direction === "ru-to-zh") {
      var writingHintNote = (displayState.writingHintUsed !== undefined ? displayState.writingHintUsed : displayState.hintUsed) ? ", с подсказкой" : "";
      var pinyinHintNote = (displayState.pinyinHintUsed !== undefined ? displayState.pinyinHintUsed : displayState.hintUsed) ? ", с подсказкой" : "";
      row("Написание", (displayState.writingComplete ? "завершено, ошибок: " : "не завершено, ошибок: ") + displayState.totalMistakes + writingHintNote, displayState.writingPerfect);
      row("Введённый pinyin", formatEntered(displayState.pinyinInput) + pinyinHintNote, displayState.pinyinOk);
    } else {
      row("Введённый перевод", displayState.russianInput, displayState.russianOk);
      row("Введённый pinyin", displayState.pinyinInput, displayState.pinyinOk);
    }
    if (isAutoDraft) {
      var note = document.createElement("div");
      note.className = "draft-note";
      note.textContent = "Проверено автоматически при открытии ответа.";
      host.appendChild(note);
    }
  }

  window.ChineseCards = {
    initRuToZh: initRuToZh,
    initZhToRu: initZhToRu,
    initBack: initBack,
    normalizePinyin: normalizePinyin,
    numericPinyinToMarked: numericPinyinToMarked,
    normalizeRussian: normalizeRussian,
    checkPinyin: checkPinyin,
    checkRussian: checkRussian,
    keyInLayout: keyInLayout,
    showAnkiAnswer: showAnkiAnswer,
    isMobileCard: isMobileCard,
    isAndroidCard: isAndroidCard
  };
}());
