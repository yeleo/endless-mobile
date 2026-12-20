/* Unified platform bridge for WeChat (wx), Douyin (tt), and Web.
 * Encapsulates:
 *  - .wasm.br instantiation (WXWebAssembly / TTWebAssembly / WebAssembly)
 *  - Local LRU asset cache (Douyin 180 MB / WeChat 512 MB)
 *  - Tencent Cloud COS 60s Presigned URL direct upload/download (.sav.gz, <= 1 MB)
 *  - Native InnerAudioContext streaming BGM (keeps audio off WASM heap)
 *  - Rewarded video ad bridge calling Module._esOnRewardedAdResult(cb, ok)
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    root.ESPlatformBridge = factory();
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";

  const AD_SLOT_NAMES = [
    "PLATINUM_RESCUE",
    "SALVAGE_TUG",
    "VIP_CONTRACT",
    "BANK_MORATORIUM",
    "DIPLOMATIC_IMMUNITY",
    "HYPER_LOGISTICS",
    "QUANTUM_CLOUD_SYNC",
  ];

  function detectRuntime() {
    if (typeof wx !== "undefined" && wx && typeof wx.getSystemInfoSync === "function") {
      return { platform: "wechat", sdk: wx, wasmApi: typeof WXWebAssembly !== "undefined" ? WXWebAssembly : null };
    }
    if (typeof tt !== "undefined" && tt && typeof tt.getSystemInfoSync === "function") {
      return { platform: "douyin", sdk: tt, wasmApi: typeof TTWebAssembly !== "undefined" ? TTWebAssembly : (typeof WebAssembly !== "undefined" ? WebAssembly : null) };
    }
    return { platform: "web", sdk: null, wasmApi: typeof WebAssembly !== "undefined" ? WebAssembly : null };
  }

  const runtime = detectRuntime();

  function createLruCache(sdk, maxBytes) {
    const INDEX_KEY = "es_lru_index_v1";
    const cacheDir = sdk && sdk.env && sdk.env.USER_DATA_PATH ? sdk.env.USER_DATA_PATH + "/es_cache" : "";
    const fs = sdk && typeof sdk.getFileSystemManager === "function" ? sdk.getFileSystemManager() : null;

    function loadIndex() {
      if (!sdk) return {};
      try {
        const raw = sdk.getStorageSync(INDEX_KEY);
        return raw && typeof raw === "object" ? raw : {};
      } catch (_) {
        return {};
      }
    }

    function saveIndex(index) {
      if (!sdk) return;
      try {
        sdk.setStorageSync(INDEX_KEY, index);
      } catch (_) {}
    }

    function ensureDir() {
      if (!fs || !cacheDir) return;
      try {
        fs.accessSync(cacheDir);
      } catch (_) {
        try {
          fs.mkdirSync(cacheDir, true);
        } catch (__) {}
      }
    }

    function evictIfNeeded(index, incomingBytes) {
      let total = incomingBytes;
      const entries = Object.keys(index).map((k) => ({ key: k, size: index[k].size || 0, ts: index[k].ts || 0 }));
      for (const e of entries) total += e.size;
      if (total <= maxBytes) return;

      entries.sort((a, b) => a.ts - b.ts);
      for (const e of entries) {
        if (total <= maxBytes) break;
        const target = index[e.key] && index[e.key].path;
        if (fs && target) {
          try {
            fs.unlinkSync(target);
          } catch (_) {}
        }
        delete index[e.key];
        total -= e.size;
      }
    }

    return {
      maxBytes,
      get(key) {
        const index = loadIndex();
        const entry = index[key];
        if (!entry) return null;
        if (fs) {
          try {
            fs.accessSync(entry.path);
          } catch (_) {
            delete index[key];
            saveIndex(index);
            return null;
          }
        }
        entry.ts = Date.now();
        saveIndex(index);
        return entry.path;
      },
      fetch(key, url, expectedBytes) {
        const cached = this.get(key);
        if (cached) return Promise.resolve(cached);
        if (!sdk || !fs || !cacheDir) {
          return Promise.resolve(url);
        }
        ensureDir();
        const safeName = key.replace(/[^a-zA-Z0-9._-]/g, "_");
        const destPath = cacheDir + "/" + safeName;
        return new Promise((resolve, reject) => {
          sdk.downloadFile({
            url,
            filePath: destPath,
            success(res) {
              if (res.statusCode !== 200) {
                reject(new Error("download failed: HTTP " + res.statusCode));
                return;
              }
              let size = expectedBytes || 0;
              try {
                const st = fs.statSync(destPath);
                if (st && typeof st.size === "number") size = st.size;
              } catch (_) {}
              const index = loadIndex();
              evictIfNeeded(index, size);
              index[key] = { path: destPath, size, ts: Date.now() };
              saveIndex(index);
              resolve(destPath);
            },
            fail: reject,
          });
        });
      },
    };
  }

  function createAudioPlayer(sdk) {
    let ctx = null;
    function ensure() {
      if (ctx) return ctx;
      if (sdk && typeof sdk.createInnerAudioContext === "function") {
        ctx = sdk.createInnerAudioContext();
        ctx.loop = true;
      } else if (typeof Audio !== "undefined") {
        ctx = new Audio();
        ctx.loop = true;
      }
      return ctx;
    }
    return {
      playBgm(url, volume) {
        const player = ensure();
        if (!player) return;
        player.src = url;
        if (typeof volume === "number") player.volume = Math.max(0, Math.min(1, volume));
        if (typeof player.play === "function") player.play();
      },
      stopBgm() {
        if (ctx && typeof ctx.stop === "function") ctx.stop();
        else if (ctx && typeof ctx.pause === "function") ctx.pause();
      },
      setVolume(volume) {
        if (ctx) ctx.volume = Math.max(0, Math.min(1, volume));
      },
    };
  }

  function httpRequest(sdk, options) {
    if (sdk && typeof sdk.request === "function") {
      return new Promise((resolve, reject) => {
        sdk.request({
          url: options.url,
          method: options.method || "GET",
          data: options.body,
          header: options.headers || {},
          responseType: options.responseType || "arraybuffer",
          success(res) {
            resolve({ status: res.statusCode, data: res.data, headers: res.header || {} });
          },
          fail: reject,
        });
      });
    }
    return fetch(options.url, {
      method: options.method || "GET",
      headers: options.headers || {},
      body: options.body,
    }).then(async (res) => ({
      status: res.status,
      data: options.responseType === "json" ? await res.json() : await res.arrayBuffer(),
      headers: Object.fromEntries(res.headers.entries()),
    }));
  }

  function createBridge(config) {
    const cfg = config || {};
    const sdk = runtime.sdk;
    const maxCacheBytes = cfg.maxCacheBytes || (runtime.platform === "douyin" ? 180 * 1024 * 1024 : 512 * 1024 * 1024);
    const lru = createLruCache(sdk, maxCacheBytes);
    const audio = createAudioPlayer(sdk);
    const adCache = new Map();

    function getAdUnitId(slotId) {
      const slotName = AD_SLOT_NAMES[slotId] || String(slotId);
      return (cfg.adUnitIds && (cfg.adUnitIds[slotName] || cfg.adUnitIds[slotId])) || "";
    }

    function isAdAvailable() {
      if (!sdk || typeof sdk.createRewardedVideoAd !== "function") return false;
      return Boolean(cfg.adUnitIds && Object.keys(cfg.adUnitIds).length > 0);
    }

    function showRewardedAd(slotId, onResult) {
      const finish = (ok) => {
        if (typeof onResult === "function") onResult(Boolean(ok));
      };
      if (!sdk || typeof sdk.createRewardedVideoAd !== "function") {
        finish(false);
        return;
      }
      const adUnitId = getAdUnitId(slotId);
      if (!adUnitId) {
        finish(false);
        return;
      }
      let ad = adCache.get(adUnitId);
      if (!ad) {
        ad = sdk.createRewardedVideoAd({ adUnitId });
        adCache.set(adUnitId, ad);
      }
      const onClose = (res) => {
        if (typeof ad.offClose === "function") ad.offClose(onClose);
        const completed = !res || res.isEnded === true;
        finish(completed);
      };
      ad.onClose(onClose);
      ad.show().catch(() => {
        ad.load()
          .then(() => ad.show())
          .catch(() => {
            if (typeof ad.offClose === "function") ad.offClose(onClose);
            finish(false);
          });
      });
    }

    // Tencent Cloud COS 60s Presigned URL direct upload/download (.sav.gz, max 1 MB).
    async function uploadCloudSave(presignedUrl, gzipBytes) {
      const MAX_SAVE_BYTES = 1024 * 1024;
      const byteLength = gzipBytes ? (gzipBytes.byteLength || gzipBytes.length || 0) : 0;
      if (byteLength <= 0 || byteLength > MAX_SAVE_BYTES) {
        throw new Error("cloud save size out of bounds (must be 1B..1MB)");
      }
      const res = await httpRequest(sdk, {
        url: presignedUrl,
        method: "PUT",
        headers: { "Content-Type": "application/gzip" },
        body: gzipBytes,
        responseType: "arraybuffer",
      });
      if (res.status < 200 || res.status >= 300) {
        throw new Error("COS upload failed: HTTP " + res.status);
      }
      return true;
    }

    async function downloadCloudSave(presignedUrl) {
      const res = await httpRequest(sdk, {
        url: presignedUrl,
        method: "GET",
        responseType: "arraybuffer",
      });
      if (res.status < 200 || res.status >= 300) {
        throw new Error("COS download failed: HTTP " + res.status);
      }
      return new Uint8Array(res.data);
    }

    function instantiateWasm(wasmPath, imports, receiveInstance) {
      if (runtime.platform === "wechat" && runtime.wasmApi) {
        return runtime.wasmApi.instantiate(wasmPath, imports).then((res) => {
          receiveInstance(res.instance, res.module);
          return res.instance.exports;
        });
      }
      if (runtime.platform === "douyin" && runtime.wasmApi && typeof runtime.wasmApi.instantiate === "function") {
        return runtime.wasmApi.instantiate(wasmPath, imports).then((res) => {
          receiveInstance(res.instance, res.module);
          return res.instance.exports;
        });
      }
      return fetch(wasmPath)
        .then((res) => res.arrayBuffer())
        .then((buf) => WebAssembly.instantiate(buf, imports))
        .then((res) => {
          receiveInstance(res.instance, res.module);
          return res.instance.exports;
        });
    }

    function getSystemInfo() {
      if (sdk && typeof sdk.getSystemInfoSync === "function") {
        return sdk.getSystemInfoSync();
      }
      return {
        screenWidth: typeof window !== "undefined" ? window.innerWidth : 1280,
        screenHeight: typeof window !== "undefined" ? window.innerHeight : 720,
      };
    }

    function createCanvas(w, h) {
      if (sdk && typeof sdk.createCanvas === "function") {
        return sdk.createCanvas();
      }
      const el = document.getElementById("canvas") || document.createElement("canvas");
      el.width = w;
      el.height = h;
      return el;
    }

    function openTextInput(title, initialText, maxBytes, submitOnConfirm) {
      if (typeof globalThis !== "undefined" && typeof globalThis.__esOpenTextInput === "function") {
        globalThis.__esOpenTextInput(title, initialText, maxBytes, submitOnConfirm);
        return;
      }
      if (sdk && typeof sdk.showKeyboard === "function") {
        const onConfirm = (res) => {
          if (typeof sdk.offKeyboardConfirm === "function") sdk.offKeyboardConfirm(onConfirm);
          if (typeof sdk.hideKeyboard === "function") sdk.hideKeyboard();
          if (typeof globalThis !== "undefined" && globalThis.Module && typeof globalThis.Module.ccall === "function") {
            globalThis.Module.ccall("esOnPlatformTextInput", null, ["string", "number"], [(res && res.value) || "", submitOnConfirm ? 1 : 0]);
          }
        };
        if (typeof sdk.onKeyboardConfirm === "function") sdk.onKeyboardConfirm(onConfirm);
        sdk.showKeyboard({ defaultValue: initialText || "", maxLength: maxBytes > 0 ? maxBytes : 128, multiple: false, confirmHold: false, confirmType: "done" });
      }
    }

    return {
      platform: runtime.platform,
      adSlotNames: AD_SLOT_NAMES,
      lru,
      audio,
      openTextInput,
      isAdAvailable,
      showRewardedAd,
      uploadCloudSave,
      downloadCloudSave,
      instantiateWasm,
      getSystemInfo,
      createCanvas,
    };
  }

  return {
    platform: runtime.platform,
    AD_SLOT_NAMES,
    createBridge,
  };
});
