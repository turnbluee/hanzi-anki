// Web Worker: запускает Python-ядро hanzi-anki в браузере через Pyodide.

let pyodide = null;
let bridge = null;
let fontSupportLoaded = false;

function reportStatus(stage, message) {
  self.postMessage({ type: "status", stage, message });
}

async function initEngine(config) {
  const indexURL = config.pyodideIndexURL || "https://cdn.jsdelivr.net/pyodide/v0.27.6/full/";
  reportStatus("loading", "Загружаю Python-рантайм (Pyodide)...");
  importScripts(`${indexURL}pyodide.js`);
  pyodide = await self.loadPyodide({ indexURL });

  reportStatus("loading", "Подключаю SQLite и пакеты...");
  await pyodide.loadPackage(["sqlite3", "micropip", "pyyaml"]);

  reportStatus("loading", "Устанавливаю genanki и ядро hanzi-anki...");
  const wheelUrl = new URL(config.wheelPath, config.baseUrl).href;
  pyodide.globals.set("_hanzi_wheel_url", wheelUrl);
  await pyodide.runPythonAsync(`
import micropip
await micropip.install(["genanki==0.13.1"])
await micropip.install([_hanzi_wheel_url], deps=False)
`);

  bridge = pyodide.pyimport("hanzi_anki.web_bridge");
  reportStatus("ready", `Движок hanzi-anki v${config.version || "0.3"} готов`);
}

async function ensureFontSupport(hasFont) {
  if (!hasFont || fontSupportLoaded) return;
  reportStatus("busy", "Подключаю поддержку шрифтов (fonttools)...");
  try {
    await pyodide.loadPackage(["fonttools", "brotli"]);
    fontSupportLoaded = true;
  } catch {
    await pyodide.runPythonAsync(`
import micropip
await micropip.install(["fonttools", "brotli"])
`);
    fontSupportLoaded = true;
  }
}

function toPythonAudioMap(audioEntries) {
  if (!audioEntries || !audioEntries.length) return null;
  const map = new Map();
  for (const [key, bytes] of audioEntries) {
    map.set(key, bytes);
  }
  return pyodide.toPy(map);
}

function toPythonFont(fontEntry) {
  if (!fontEntry || !fontEntry.bytes) return null;
  return pyodide.toPy([fontEntry.name, fontEntry.bytes]);
}

function destroyProxy(proxy) {
  if (proxy && typeof proxy.destroy === "function") {
    try {
      proxy.destroy();
    } catch {
      // ignore already-destroyed proxy
    }
  }
}

function bytesProxyToBuffer(proxy) {
  try {
    const arr = proxy.toJs({ create_proxies: false });
    return arr.buffer.slice(arr.byteOffset, arr.byteOffset + arr.byteLength);
  } finally {
    destroyProxy(proxy);
  }
}

self.onmessage = async (event) => {
  const { id, action, payload } = event.data;
  try {
    if (action === "init") {
      await initEngine(payload);
      self.postMessage({ id, ok: true, result: { ready: true } });
      return;
    }

    if (!bridge) {
      throw new Error("Движок ещё загружается. Подождите несколько секунд.");
    }

    if (action === "check") {
      await ensureFontSupport(Boolean(payload.font && payload.font.bytes));
      let pyAudio = null;
      let pyFont = null;
      try {
        pyAudio = toPythonAudioMap(payload.audio);
        pyFont = toPythonFont(payload.font);
        const reportJson = bridge.check_project(payload.projectJson, pyAudio, pyFont);
        self.postMessage({ id, ok: true, result: JSON.parse(reportJson) });
      } finally {
        destroyProxy(pyAudio);
        destroyProxy(pyFont);
      }
      return;
    }

    if (action === "build") {
      await ensureFontSupport(Boolean(payload.font && payload.font.bytes));
      let pyAudio = null;
      let pyFont = null;
      let pyTuple = null;
      let rawBytesProxy = null;
      try {
        pyAudio = toPythonAudioMap(payload.audio);
        pyFont = toPythonFont(payload.font);
        pyTuple = bridge.build_project(payload.projectJson, pyAudio, pyFont);
        const parts = pyTuple.toJs({ depth: 1 });
        rawBytesProxy = parts[1];
        const meta = JSON.parse(parts[0]);
        const buffer = bytesProxyToBuffer(rawBytesProxy);
        rawBytesProxy = null;
        self.postMessage({ id, ok: true, result: { meta, buffer } }, [buffer]);
      } finally {
        destroyProxy(rawBytesProxy);
        destroyProxy(pyTuple);
        destroyProxy(pyAudio);
        destroyProxy(pyFont);
      }
      return;
    }

    if (action === "exportZip") {
      let pyAudio = null;
      let pyFont = null;
      let pyTuple = null;
      let rawBytesProxy = null;
      try {
        pyAudio = toPythonAudioMap(payload.audio);
        pyFont = toPythonFont(payload.font);
        pyTuple = bridge.export_project_zip(payload.projectJson, pyAudio, pyFont);
        const parts = pyTuple.toJs({ depth: 1 });
        rawBytesProxy = parts[1];
        const meta = JSON.parse(parts[0]);
        const buffer = bytesProxyToBuffer(rawBytesProxy);
        rawBytesProxy = null;
        self.postMessage({ id, ok: true, result: { meta, buffer } }, [buffer]);
      } finally {
        destroyProxy(rawBytesProxy);
        destroyProxy(pyTuple);
        destroyProxy(pyAudio);
        destroyProxy(pyFont);
      }
      return;
    }

    if (action === "importZip") {
      const pyZip = pyodide.toPy(payload.bytes);
      let pyTuple = null;
      let pyAudioDict = null;
      let pyFontTuple = null;
      let audioMap = null;
      let fBytesProxy = null;
      try {
        pyTuple = bridge.import_project_zip(pyZip);
        const parts = pyTuple.toJs({ depth: 1 });
        const project = JSON.parse(parts[0]);
        pyAudioDict = parts[1];
        pyFontTuple = parts[2];

        const audio = [];
        const transferables = [];
        audioMap = pyAudioDict.toJs({ depth: 1 });
        destroyProxy(pyAudioDict);
        pyAudioDict = null;
        for (const [key, valProxy] of audioMap.entries()) {
          audioMap.delete(key);
          const buf = bytesProxyToBuffer(valProxy);
          audio.push([key, buf]);
          transferables.push(buf);
        }

        let font = null;
        if (pyFontTuple) {
          const fontParts = pyFontTuple.toJs({ depth: 1 });
          destroyProxy(pyFontTuple);
          pyFontTuple = null;
          fBytesProxy = fontParts[1];
          const fBuf = bytesProxyToBuffer(fBytesProxy);
          fBytesProxy = null;
          font = { name: fontParts[0], buffer: fBuf };
          transferables.push(fBuf);
        }
        self.postMessage({ id, ok: true, result: { project, audio, font } }, transferables);
      } finally {
        if (audioMap) {
          for (const valProxy of audioMap.values()) destroyProxy(valProxy);
        }
        destroyProxy(fBytesProxy);
        destroyProxy(pyFontTuple);
        destroyProxy(pyAudioDict);
        destroyProxy(pyTuple);
        destroyProxy(pyZip);
      }
      return;
    }

    throw new Error(`Неизвестное действие воркера: ${action}`);
  } catch (err) {
    self.postMessage({
      id,
      ok: false,
      error: err && err.message ? String(err.message) : String(err),
    });
  }
};
