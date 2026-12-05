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
  } catch {
    await pyodide.runPythonAsync(`
import micropip
await micropip.install(["fonttools"])
`);
  }
  fontSupportLoaded = true;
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

function bytesProxyToBuffer(proxy) {
  const arr = proxy.toJs({ create_proxies: false });
  if (proxy && typeof proxy.destroy === "function") proxy.destroy();
  return arr.buffer.slice(arr.byteOffset, arr.byteOffset + arr.byteLength);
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
      const pyAudio = toPythonAudioMap(payload.audio);
      const pyFont = toPythonFont(payload.font);
      try {
        const reportJson = bridge.check_project(payload.projectJson, pyAudio, pyFont);
        self.postMessage({ id, ok: true, result: JSON.parse(reportJson) });
      } finally {
        if (pyAudio) pyAudio.destroy();
        if (pyFont) pyFont.destroy();
      }
      return;
    }

    if (action === "build") {
      await ensureFontSupport(Boolean(payload.font && payload.font.bytes));
      const pyAudio = toPythonAudioMap(payload.audio);
      const pyFont = toPythonFont(payload.font);
      try {
        const pyTuple = bridge.build_project(payload.projectJson, pyAudio, pyFont);
        const [metaJson, rawBytesProxy] = pyTuple.toJs({ depth: 1 });
        pyTuple.destroy();
        const meta = JSON.parse(metaJson);
        const buffer = bytesProxyToBuffer(rawBytesProxy);
        self.postMessage({ id, ok: true, result: { meta, buffer } }, [buffer]);
      } finally {
        if (pyAudio) pyAudio.destroy();
        if (pyFont) pyFont.destroy();
      }
      return;
    }

    if (action === "exportZip") {
      const pyAudio = toPythonAudioMap(payload.audio);
      const pyFont = toPythonFont(payload.font);
      try {
        const pyTuple = bridge.export_project_zip(payload.projectJson, pyAudio, pyFont);
        const [metaJson, rawBytesProxy] = pyTuple.toJs({ depth: 1 });
        pyTuple.destroy();
        const meta = JSON.parse(metaJson);
        const buffer = bytesProxyToBuffer(rawBytesProxy);
        self.postMessage({ id, ok: true, result: { meta, buffer } }, [buffer]);
      } finally {
        if (pyAudio) pyAudio.destroy();
        if (pyFont) pyFont.destroy();
      }
      return;
    }

    if (action === "importZip") {
      const pyZip = pyodide.toPy(payload.bytes);
      try {
        const pyTuple = bridge.import_project_zip(pyZip);
        const [projectJson, pyAudioDict, pyFontTuple] = pyTuple.toJs({ depth: 1 });
        pyTuple.destroy();
        const project = JSON.parse(projectJson);

        const audio = [];
        const transferables = [];
        const audioMap = pyAudioDict.toJs({ depth: 1 });
        pyAudioDict.destroy();
        for (const [key, valProxy] of audioMap.entries()) {
          const buf = bytesProxyToBuffer(valProxy);
          audio.push([key, buf]);
          transferables.push(buf);
        }

        let font = null;
        if (pyFontTuple) {
          const [fname, fBytesProxy] = pyFontTuple.toJs({ depth: 1 });
          pyFontTuple.destroy();
          const fBuf = bytesProxyToBuffer(fBytesProxy);
          font = { name: fname, buffer: fBuf };
          transferables.push(fBuf);
        }
        self.postMessage({ id, ok: true, result: { project, audio, font } }, transferables);
      } finally {
        pyZip.destroy();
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
