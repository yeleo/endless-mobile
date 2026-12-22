// Entry point for WeChat (wx) / Douyin (tt) minigame runtime.
// Strictly keeps main package <= 2 MB: adapter + loader + bridges + .wasm.br.
require("./js/weapp_adapter.js");

const bridge = require("./js/platform_bridge.js");

const CONFIG = {
  wasmPath: "wasm/endless-sky-web.wasm.br",
  cdnBaseUrl: "https://cdn.example.com/endless-sky",
  coreTarUrl: "https://cdn.example.com/endless-sky/core.tar",
  // LRU cache cap: Douyin 180 MB / WeChat 512 MB
  maxCacheBytes: bridge.platform === "douyin" ? 180 * 1024 * 1024 : 512 * 1024 * 1024,
  adUnitIds: {},
};

const api = bridge.createBridge(CONFIG);
const g = typeof globalThis !== "undefined" ? globalThis : (typeof GameGlobal !== "undefined" ? GameGlobal : {});
g.__esMinigameBridge = api;
g.__ES_CDN_BASE_URL = CONFIG.cdnBaseUrl;

// Initialize cross-platform bridges in the unified global scope.
require("./js/cdn_loader.js");
require("./js/platform_input.js");
require("./js/audio_bridge.js");

function readFileBytes(localPath) {
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  if (sdk && typeof sdk.getFileSystemManager === "function") {
    const fs = sdk.getFileSystemManager();
    return fs.readFileSync(localPath);
  }
  return null;
}

async function fetchAndMountCore(mod) {
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  if (sdk && api.lru && typeof api.lru.fetch === "function") {
    const localTar = await api.lru.fetch("core.tar", CONFIG.coreTarUrl);
    const bytes = readFileBytes(localTar);
    if (!bytes) throw new Error("Failed to read cached core.tar: " + localTar);
    return bridge.unpackTarToFs(bytes, mod.FS);
  }
  const resp = await fetch(CONFIG.coreTarUrl);
  if (!resp.ok) throw new Error("Failed to fetch core.tar: HTTP " + resp.status);
  const ab = await resp.arrayBuffer();
  return bridge.unpackTarToFs(ab, mod.FS);
}

async function boot() {
  if (typeof g.__esUpdateSafeArea === "function") g.__esUpdateSafeArea();
  const sysInfo = api.getSystemInfo();
  const canvas = g.__esMainCanvas || api.createCanvas(sysInfo.screenWidth, sysInfo.screenHeight);
  console.log("[ES-Minigame] boot platform=", api.platform, "viewport=", sysInfo.screenWidth, "x", sysInfo.screenHeight, "safeArea=", JSON.stringify(g.__esSafeArea || null));

  const createEndlessSkyModule = require("./endless-sky-web.js");
  const mod = await createEndlessSkyModule({
    noInitialRun: true,
    canvas,
    instantiateWasm: (imports, receiveInstance) => {
      return api.instantiateWasm(CONFIG.wasmPath, imports, receiveInstance);
    },
    print: (text) => console.log("[ES]", text),
    printErr: (text) => console.error("[ES]", text),
  });

  g.Module = mod;
  g.__esFlushSaves = function (syncMode) {
    return api.flushSaves(mod.FS, Boolean(syncMode));
  };

  // Mount remote core.tar into Emscripten MEMFS before C++ main() runs Files::Init().
  const unpackedCount = await fetchAndMountCore(mod);
  console.log("[ES-Minigame] core.tar unpacked files=", unpackedCount);

  // Hydrate persistent saves from USER_DATA_PATH/saves into MEMFS /saves.
  const saveCount = api.hydrateSaves(mod.FS);
  console.log("[ES-Minigame] saves hydrated files=", saveCount);

  // Persist saves and pause audio/main loop when the minigame moves to background.
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  function dispatchVisibilityChange() {
    try {
      if (g.document && typeof g.document.dispatchEvent === "function") {
        const evt = (typeof Event === "function") ? new Event("visibilitychange") : { type: "visibilitychange" };
        g.document.dispatchEvent(evt);
      }
    } catch (_) {}
  }
  if (sdk && typeof sdk.onHide === "function") {
    sdk.onHide(() => {
      try {
        if (g.document) { g.document.hidden = true; g.document.visibilityState = "hidden"; }
        dispatchVisibilityChange();
        if (g.__esAudioBridge && typeof g.__esAudioBridge.pauseAll === "function") g.__esAudioBridge.pauseAll();
        if (typeof mod.pauseMainLoop === "function") mod.pauseMainLoop();
        if (api.lru && typeof api.lru.flush === "function") api.lru.flush(true);
        api.flushSaves(mod.FS, true);
      } catch (_) {}
    });
  }
  if (sdk && typeof sdk.onShow === "function") {
    sdk.onShow(() => {
      try {
        if (g.document) { g.document.hidden = false; g.document.visibilityState = "visible"; }
        dispatchVisibilityChange();
        if (typeof mod.resumeMainLoop === "function") mod.resumeMainLoop();
        if (g.__esAudioBridge && typeof g.__esAudioBridge.resumeAll === "function") g.__esAudioBridge.resumeAll();
      } catch (_) {}
    });
  }

  mod.callMain([]);
  return mod;
}

if (typeof module === "object" && module.exports) {
  module.exports = { boot, api, CONFIG };
}

if (!g.__ES_DEFER_AUTOBOOT) {
  boot().catch((err) => {
    console.error("[ES-Minigame] fatal boot error:", err);
  });
}
