// Entry point for WeChat (wx) / Douyin (tt) minigame runtime.
// Strictly keeps main package <= 2 MB: loader + platform bridge + .wasm.br.
const bridge = require("../shared/platform_bridge.js");

const CONFIG = {
  wasmPath: "wasm/endless-sky-web.wasm.br",
  cdnBaseUrl: "https://cdn.example.com/endless-sky",
  coreBundleUrl: "https://cdn.example.com/endless-sky/assets/core/manifest.json",
  apiBaseUrl: "https://api.example.com",
  // LRU cache cap: Douyin 180 MB / WeChat 512 MB
  maxCacheBytes: bridge.platform === "douyin" ? 180 * 1024 * 1024 : 512 * 1024 * 1024,
  adUnitIds: {},
};

const api = bridge.createBridge(CONFIG);

if (typeof GameGlobal !== "undefined") {
  GameGlobal.__esMinigameBridge = api;
} else if (typeof window !== "undefined") {
  window.__esMinigameBridge = api;
}

async function boot() {
  const sysInfo = api.getSystemInfo();
  const canvas = api.createCanvas(sysInfo.screenWidth, sysInfo.screenHeight);
  console.log("[ES-Minigame] boot platform=", api.platform, "viewport=", sysInfo.screenWidth, "x", sysInfo.screenHeight);

  const createEndlessSkyModule = require("./endless-sky-web.js");
  const mod = await createEndlessSkyModule({
    canvas,
    instantiateWasm: (imports, receiveInstance) => {
      return api.instantiateWasm(CONFIG.wasmPath, imports, receiveInstance);
    },
    print: (text) => console.log("[ES]", text),
    printErr: (text) => console.error("[ES]", text),
  });

  if (typeof GameGlobal !== "undefined") {
    GameGlobal.Module = mod;
  } else if (typeof window !== "undefined") {
    window.Module = mod;
  }
}

boot().catch((err) => {
  console.error("[ES-Minigame] fatal boot error:", err);
});
