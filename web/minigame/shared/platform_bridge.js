/* Unified platform bridge for WeChat (wx), Douyin (tt), and Web.
 * Encapsulates:
 *  - .wasm.br instantiation (WXWebAssembly / TTWebAssembly / WebAssembly)
 *  - Local LRU asset cache (Douyin 180 MB / WeChat 512 MB)
 *  - Local saves bidirectional sync (USER_DATA_PATH/saves <-> MEMFS /saves)
 *  - Native InnerAudioContext streaming BGM (keeps audio off WASM heap)
 *  - 6-slot rewarded video ad bridge calling Module._esOnRewardedAdResult(cb, ok)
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
    const FLUSH_DEBOUNCE_MS = 1500;
    const cacheDir = sdk && sdk.env && sdk.env.USER_DATA_PATH ? sdk.env.USER_DATA_PATH + "/es_cache" : "";
    const fs = sdk && typeof sdk.getFileSystemManager === "function" ? sdk.getFileSystemManager() : null;
    let indexCache = null;
    let flushTimer = null;
    let dirty = false;

    function loadIndex() {
      if (indexCache !== null) return indexCache;
      if (!sdk) {
        indexCache = {};
        return indexCache;
      }
      try {
        const raw = sdk.getStorageSync(INDEX_KEY);
        indexCache = raw && typeof raw === "object" ? raw : {};
      } catch (_) {
        indexCache = {};
      }
      return indexCache;
    }

    function flushIndexNow() {
      if (flushTimer !== null) {
        clearTimeout(flushTimer);
        flushTimer = null;
      }
      if (!dirty || !sdk || !indexCache) return;
      dirty = false;
      try {
        sdk.setStorageSync(INDEX_KEY, indexCache);
      } catch (_) {}
    }

    function saveIndex(index) {
      indexCache = index;
      dirty = true;
      if (!sdk) return;
      if (flushTimer === null) {
        flushTimer = setTimeout(flushIndexNow, FLUSH_DEBOUNCE_MS);
      }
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
      flush: flushIndexNow,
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

  // Minimal POSIX ustar TAR unpacker into Emscripten MEMFS (zero external dependencies).
  function unpackTarToFs(arrayBuffer, FS) {
    if (!arrayBuffer || !FS) return 0;
    const bytes = arrayBuffer instanceof Uint8Array ? arrayBuffer : new Uint8Array(arrayBuffer);
    const dec = typeof TextDecoder !== "undefined" ? new TextDecoder("utf-8") : null;
    function readStr(offset, len) {
      let end = offset;
      const limit = offset + len;
      while (end < limit && bytes[end] !== 0) end++;
      const slice = bytes.subarray(offset, end);
      if (dec) return dec.decode(slice);
      let s = "";
      for (let i = 0; i < slice.length; i++) s += String.fromCharCode(slice[i]);
      return s;
    }
    function mkdirpFs(dirPath) {
      const parts = dirPath.split("/").filter(Boolean);
      let cur = "";
      for (const part of parts) {
        cur += "/" + part;
        try { FS.mkdir(cur); } catch (_) {}
      }
    }

    let offset = 0;
    let fileCount = 0;
    while (offset + 512 <= bytes.length) {
      if (bytes[offset] === 0) break;
      const name = readStr(offset, 100);
      const sizeStr = readStr(offset + 124, 12).trim();
      const typeFlag = bytes[offset + 156];
      const prefix = readStr(offset + 345, 155);
      const size = sizeStr ? parseInt(sizeStr, 8) : 0;
      const fullName = (prefix ? prefix + "/" + name : name).replace(/^\.\/+/, "").replace(/^\/+/, "");
      offset += 512;

      if (fullName) {
        const target = "/" + fullName;
        if (typeFlag === 53 /* '5' dir */ || fullName.endsWith("/")) {
          mkdirpFs(target.replace(/\/+$/, ""));
        } else if (typeFlag === 0 || typeFlag === 48 /* '0' regular file */) {
          const parent = target.slice(0, target.lastIndexOf("/"));
          if (parent) mkdirpFs(parent);
          const payload = bytes.subarray(offset, offset + size);
          FS.writeFile(target, payload);
          fileCount++;
        }
      }
      offset += Math.ceil(size / 512) * 512;
    }
    return fileCount;
  }

  function createSaveSync(sdk) {
    const fs = sdk && typeof sdk.getFileSystemManager === "function" ? sdk.getFileSystemManager() : null;
    const baseDir = sdk && sdk.env && sdk.env.USER_DATA_PATH ? sdk.env.USER_DATA_PATH + "/saves" : "";
    const syncedMeta = new Map();

    function fnv1a(bytes) {
      let h = 0x811c9dc5;
      for (let i = 0; i < bytes.length; i++) {
        h ^= bytes[i];
        h = (h + ((h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24))) >>> 0;
      }
      return h >>> 0;
    }

    function ensureHostDir(dir) {
      if (!fs || !dir) return;
      try { fs.accessSync(dir); } catch (_) {
        try { fs.mkdirSync(dir, true); } catch (__) {}
      }
    }

    function ensureMemfsDir(FS, dir) {
      const parts = dir.split("/").filter(Boolean);
      let cur = "";
      for (const p of parts) {
        cur += "/" + p;
        try { FS.mkdir(cur); } catch (_) {}
      }
    }

    function hydrateSaves(FS) {
      if (!FS) return 0;
      ensureMemfsDir(FS, "/saves");
      if (!fs || !baseDir) return 0;
      ensureHostDir(baseDir);
      syncedMeta.clear();
      let count = 0;
      function walk(hostDir, memDir) {
        let names = [];
        try { names = fs.readdirSync(hostDir) || []; } catch (_) { return; }
        for (const n of names) {
          if (!n || n === "." || n === "..") continue;
          const hp = hostDir + "/" + n;
          const mp = memDir + "/" + n;
          let st = null;
          try { st = fs.statSync(hp); } catch (_) { continue; }
          if (st && typeof st.isDirectory === "function" && st.isDirectory()) {
            ensureMemfsDir(FS, mp);
            walk(hp, mp);
          } else {
            try {
              const data = fs.readFileSync(hp);
              const u8 = new Uint8Array(data);
              FS.writeFile(mp, u8);
              syncedMeta.set(mp, { hostPath: hp, size: u8.length, hash: fnv1a(u8) });
              count++;
            } catch (_) {}
          }
        }
      }
      walk(baseDir, "/saves");
      return count;
    }

    function flushSaves(FS) {
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      const fsApi = FS || (g && g.Module && g.Module.FS);
      if (!fsApi || !fs || !baseDir) return 0;
      ensureHostDir(baseDir);
      let written = 0;
      const seen = new Set();
      function walk(memDir, hostDir) {
        let names = [];
        try { names = fsApi.readdir(memDir) || []; } catch (_) { return; }
        for (const n of names) {
          if (!n || n === "." || n === "..") continue;
          const mp = memDir + "/" + n;
          const hp = hostDir + "/" + n;
          let st = null;
          try { st = fsApi.stat(mp); } catch (_) { continue; }
          if (st && typeof fsApi.isDir === "function" && fsApi.isDir(st.mode)) {
            ensureHostDir(hp);
            walk(mp, hp);
          } else {
            seen.add(mp);
            try {
              const data = fsApi.readFile(mp);
              const hash = fnv1a(data);
              const prev = syncedMeta.get(mp);
              if (prev && prev.size === data.length && prev.hash === hash) {
                continue;
              }
              const ab = data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength);
              fs.writeFileSync(hp, ab);
              syncedMeta.set(mp, { hostPath: hp, size: data.length, hash });
              written++;
            } catch (_) {}
          }
        }
      }
      walk("/saves", baseDir);
      // Remove host files deleted from MEMFS since last flush.
      for (const [mp, meta] of syncedMeta.entries()) {
        if (!seen.has(mp)) {
          if (meta && meta.hostPath) {
            try { fs.unlinkSync(meta.hostPath); } catch (_) {}
          }
          syncedMeta.delete(mp);
        }
      }
      return written;
    }

    return { hydrateSaves, flushSaves, baseDir };
  }

  function createBridge(config) {
    const cfg = config || {};
    const sdk = runtime.sdk;
    const maxCacheBytes = cfg.maxCacheBytes || (runtime.platform === "douyin" ? 180 * 1024 * 1024 : 512 * 1024 * 1024);
    const lru = createLruCache(sdk, maxCacheBytes);
    const audio = createAudioPlayer(sdk);
    const saveSync = createSaveSync(sdk);
    const adCache = new Map();

    function getAdUnitId(slotId) {
      const slotName = AD_SLOT_NAMES[slotId] || String(slotId);
      return (cfg.adUnitIds && (cfg.adUnitIds[slotName] || cfg.adUnitIds[slotId])) || "";
    }

    function isMockAdEnabled() {
      if (runtime.platform !== "web") return false;
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      if (g && g.__esMockAd === true) return true;
      try {
        if (typeof window !== "undefined" && window.location && window.location.search) {
          return /[?&]mock_ad=1(?:&|$)/.test(window.location.search);
        }
      } catch (_) {}
      return false;
    }

    function ensureAdStats() {
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      if (!g) return null;
      if (!g.__esAdStats || typeof g.__esAdStats !== "object") {
        g.__esAdStats = { calls: [], granted: 0 };
      }
      return g.__esAdStats;
    }

    function isAdAvailable() {
      if (isMockAdEnabled()) return true;
      if (!sdk || typeof sdk.createRewardedVideoAd !== "function") return false;
      return Boolean(cfg.adUnitIds && Object.keys(cfg.adUnitIds).length > 0);
    }

    let adInFlight = false;

    function showRewardedAd(slotId, onResult) {
      let settled = false;
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        adInFlight = false;
        if (typeof onResult === "function") onResult(Boolean(ok));
      };
      if (adInFlight) {
        if (typeof onResult === "function") onResult(false);
        return;
      }
      adInFlight = true;
      if (isMockAdEnabled()) {
        const slotName = AD_SLOT_NAMES[slotId] || String(slotId);
        const stats = ensureAdStats();
        if (stats) stats.calls.push({ slot: slotName, slotId, ts: Date.now() });
        const delayMs = Number((typeof globalThis !== "undefined" && globalThis.__esMockAdDelayMs) || 150);
        setTimeout(() => {
          if (stats) stats.granted += 1;
          finish(true);
        }, delayMs);
        return;
      }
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
      const cleanup = () => {
        if (typeof ad.offClose === "function") ad.offClose(onClose);
        if (typeof ad.offError === "function") ad.offError(onError);
      };
      const onClose = (res) => {
        cleanup();
        const completed = !res || res.isEnded === true;
        finish(completed);
      };
      const onError = () => {
        cleanup();
        finish(false);
      };
      ad.onClose(onClose);
      if (typeof ad.onError === "function") ad.onError(onError);
      ad.show().catch(() => {
        ad.load()
          .then(() => ad.show())
          .catch(() => {
            cleanup();
            finish(false);
          });
      });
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

    let lastHandledInviteToken = "";
    function handleInviteQuery(queryObj) {
      if (!queryObj) return;
      let token = "";
      if (typeof queryObj === "string") {
        const m = queryObj.match(/(?:^|[?&])invite=([^&#]+)/);
        if (m && m[1]) {
          try {
            token = decodeURIComponent(m[1]);
          } catch (_) {
            return;
          }
        }
      } else if (typeof queryObj === "object" && queryObj.invite) {
        token = String(queryObj.invite);
      }
      if (!token) return;
      if (token === lastHandledInviteToken) return;
      lastHandledInviteToken = token;
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      if (g) g.__esPendingInviteToken = token;
      if (g && g.Module && typeof g.Module._esOnShareInviteReceived === "function") {
        try {
          if (typeof g.Module.ccall === "function") {
            g.Module.ccall("esOnShareInviteReceived", null, ["string"], [token]);
          }
          g.__esPendingInviteToken = "";
        } catch (_) {}
      }
    }

    function flushPendingInvite() {
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      if (!g || !g.__esPendingInviteToken) return;
      if (g.Module && typeof g.Module.ccall === "function" && typeof g.Module._esOnShareInviteReceived === "function") {
        const token = g.__esPendingInviteToken;
        g.__esPendingInviteToken = "";
        try {
          g.Module.ccall("esOnShareInviteReceived", null, ["string"], [token]);
        } catch (_) {}
      }
    }

    const SWIZZLE_HEX = [
      "#d94033", "#d1388c", "#3db84d", "#33b894", "#3d73e0", "#429edb", "#8c2929",
      "#eb2e2e", "#e07a7a", "#292e38", "#616670", "#ebf0f5", "#387a9e", "#2e57e6",
      "#7aa3eb", "#297575", "#29dbdb", "#85dbdb", "#297a33", "#2ed638", "#85d685",
      "#9e8529", "#ebd12e", "#e0d180", "#8c2e85", "#e038d1", "#d185d1", "#c28524",
      "#1a1a1f",
    ];

    function createPosterCanvas(w, h) {
      if (sdk && typeof sdk.createOffscreenCanvas === "function") {
        try {
          return sdk.createOffscreenCanvas({ type: "2d", width: w, height: h });
        } catch (_) {}
      }
      if (sdk && typeof sdk.createCanvas === "function") {
        try {
          const c = sdk.createCanvas();
          c.width = w;
          c.height = h;
          return c;
        } catch (_) {}
      }
      if (typeof document !== "undefined" && typeof document.createElement === "function") {
        const c = document.createElement("canvas");
        c.width = w;
        c.height = h;
        return c;
      }
      return null;
    }

    function drawChamferedRect(ctx, x, y, w, h, cut) {
      ctx.beginPath();
      ctx.moveTo(x + cut, y);
      ctx.lineTo(x + w - cut, y);
      ctx.lineTo(x + w, y + cut);
      ctx.lineTo(x + w, y + h - cut);
      ctx.lineTo(x + w - cut, y + h);
      ctx.lineTo(x + cut, y + h);
      ctx.lineTo(x, y + h - cut);
      ctx.lineTo(x, y + cut);
      ctx.closePath();
    }

    function hexToRgba(hex, alpha) {
      const m = /^#?([a-f\d]{2})([a-f\d]{2})([a-f\d]{2})$/i.exec(String(hex || ""));
      if (!m) return `rgba(66,158,219,${alpha})`;
      return `rgba(${parseInt(m[1], 16)},${parseInt(m[2], 16)},${parseInt(m[3], 16)},${alpha})`;
    }

    function renderDrillPoster(meta) {
      const W = 750;
      const H = 600;
      const m = meta && typeof meta === "object" ? meta : {};
      const swIdx = Math.max(0, Math.min(28, Number(m.swizzle) || 0));
      const accent = SWIZZLE_HEX[swIdx] || "#429edb";
      const captain = String(m.captainName || "星际舰长");
      const shipName = String(m.shipName || "麻雀");
      const swizzleName = String(m.swizzleName || "商盟钴蓝");
      const timeText = String(m.timeText || "00:00.0");
      const defeated = Number.isFinite(Number(m.defeated)) ? Number(m.defeated) : 0;
      const total = Number.isFinite(Number(m.total)) ? Number(m.total) : 0;
      const victory = Boolean(m.victory);
      const deltaText = String(m.deltaText || (victory ? "首战清剿纪录已归档" : "模拟演习不损耗真实舰体与星际账户"));

      const canvas = createPosterCanvas(W, H);
      if (!canvas || typeof canvas.getContext !== "function") {
        return "";
      }
      const ctx = canvas.getContext("2d");
      if (!ctx) return "";

      // Deep space background gradient.
      const bgGrad = ctx.createLinearGradient(0, 0, 0, H);
      bgGrad.addColorStop(0, "#05070c");
      bgGrad.addColorStop(0.5, "#0b101b");
      bgGrad.addColorStop(1, "#06080f");
      ctx.fillStyle = bgGrad;
      ctx.fillRect(0, 0, W, H);

      // Subtle swizzle-tinted nebula wash.
      if (typeof ctx.createRadialGradient === "function") {
        const neb = ctx.createRadialGradient(W * 0.5, H * 0.44, 24, W * 0.5, H * 0.44, 380);
        neb.addColorStop(0, hexToRgba(accent, 0.20));
        neb.addColorStop(0.55, hexToRgba(accent, 0.06));
        neb.addColorStop(1, "rgba(0,0,0,0)");
        ctx.fillStyle = neb;
        ctx.fillRect(0, 0, W, H);
      }

      // Deterministic starfield.
      let seed = 0x5f3759df ^ (swIdx * 2654435761);
      const rand = () => {
        seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
        return seed / 4294967296;
      };
      for (let i = 0; i < 120; ++i) {
        const sx = rand() * W;
        const sy = rand() * H;
        const sr = 0.6 + rand() * 1.4;
        const alpha = 0.22 + rand() * 0.65;
        ctx.fillStyle = `rgba(218,228,245,${alpha.toFixed(2)})`;
        ctx.beginPath();
        ctx.arc(sx, sy, sr, 0, Math.PI * 2);
        ctx.fill();
      }

      // Outer chamfered dark charcoal metallic panel.
      drawChamferedRect(ctx, 28, 28, W - 56, H - 56, 18);
      ctx.fillStyle = "rgba(18, 22, 30, 0.84)";
      ctx.fill();
      const borderGrad = ctx.createLinearGradient(28, 28, W - 28, H - 28);
      borderGrad.addColorStop(0, "rgba(185, 198, 214, 0.55)");
      borderGrad.addColorStop(0.5, "rgba(86, 98, 115, 0.35)");
      borderGrad.addColorStop(1, hexToRgba(accent, 0.65));
      ctx.strokeStyle = borderGrad;
      ctx.lineWidth = 2;
      ctx.stroke();

      // Top accent bar.
      ctx.fillStyle = accent;
      ctx.fillRect(62, 56, 68, 4);

      const fontFamily = '"PingFang SC","Microsoft YaHei","Noto Sans CJK SC",sans-serif';
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";

      // Header title.
      ctx.fillStyle = "#e8eef7";
      ctx.font = `600 28px ${fontFamily}`;
      ctx.fillText("《沧茫星穹》战术演习战报", W / 2, 92);

      // Subtle badge text.
      ctx.fillStyle = victory ? hexToRgba(accent, 0.95) : "#a8b3c2";
      ctx.font = `500 18px ${fontFamily}`;
      ctx.fillText(victory ? "清剿完成 · 同波次模拟记录" : "战术演习结算", W / 2, 130);

      // Pilot & Flagship & Livery info.
      ctx.fillStyle = "#cfd7e3";
      ctx.font = `400 20px ${fontFamily}`;
      ctx.fillText(`舰长「${captain}」 · 旗舰「${shipName}」`, W / 2, 186);

      // Livery swatch chip.
      ctx.fillStyle = accent;
      ctx.beginPath();
      ctx.arc(W / 2 - 74, 224, 7, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#9fb0c4";
      ctx.font = `400 18px ${fontFamily}`;
      ctx.fillText(`涂装「${swizzleName}」`, W / 2 + 12, 224);

      // Hero time block.
      drawChamferedRect(ctx, 118, 260, W - 236, 146, 12);
      ctx.fillStyle = "rgba(9, 12, 18, 0.72)";
      ctx.fill();
      ctx.strokeStyle = hexToRgba(accent, 0.48);
      ctx.lineWidth = 1.5;
      ctx.stroke();

      ctx.fillStyle = "#f4f7fb";
      ctx.font = `700 72px "Consolas","Menlo",${fontFamily}`;
      ctx.fillText(timeText, W / 2, 326);

      ctx.fillStyle = "#a5b4c7";
      ctx.font = `400 18px ${fontFamily}`;
      ctx.fillText(`清剿敌舰 ${defeated} / ${total}`, W / 2, 380);

      // Record delta / status line.
      ctx.fillStyle = victory ? "#d7e8ff" : "#96a3b5";
      ctx.font = `500 19px ${fontFamily}`;
      ctx.fillText(deltaText, W / 2, 444);

      // Bottom hard-sci-fi invite line.
      ctx.fillStyle = "rgba(130, 145, 165, 0.25)";
      ctx.fillRect(72, 488, W - 144, 1);

      ctx.fillStyle = "#c8d2df";
      ctx.font = `400 17px ${fontFamily}`;
      ctx.fillText("同波次试驾邀约已就绪 · 受邀新舰长首航停港可领 25,000 信用点启动补给", W / 2, 520);

      ctx.fillStyle = "#6c7a8e";
      ctx.font = `400 14px ${fontFamily}`;
      ctx.fillText("星港全息记录终端 · 模拟演习不损耗真实舰体与星际账户", W / 2, 548);

      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      let outputUrl = "";
      if (sdk && typeof canvas.toTempFilePathSync === "function") {
        try {
          outputUrl = String(canvas.toTempFilePathSync({ width: W, height: H, destWidth: W, destHeight: H, fileType: "png" }) || "");
        } catch (_) {}
      }
      if (!outputUrl && typeof canvas.toDataURL === "function") {
        try {
          outputUrl = String(canvas.toDataURL("image/png") || "");
        } catch (_) {}
      }
      lastRenderedPosterCanvas = canvas;
      if (g) {
        g.__esLastPoster = {
          platform: runtime.platform,
          width: W,
          height: H,
          url: outputUrl,
          meta: { captain, shipName, swizzle: swIdx, swizzleName, timeText, defeated, total, victory, deltaText },
        };
      }
      return outputUrl;
    }

    let lastRenderedPosterCanvas = null;

    function saveDrillPoster(meta, callback) {
      const done = (ok, msg) => {
        if (typeof callback === "function") {
          try { callback(Boolean(ok), String(msg || "")); } catch (_) {}
        }
      };
      const url = renderDrillPoster(meta);
      if (!url) {
        done(false, "战报海报渲染失败");
        return;
      }
      if (sdk && typeof sdk.saveImageToPhotosAlbum === "function") {
        const doSave = (filePath) => {
          sdk.saveImageToPhotosAlbum({
            filePath,
            success: () => done(true, "战报海报已保存至系统相册"),
            fail: (err) => {
              const errMsg = String((err && err.errMsg) || "");
              if (/auth deny|deny|permission/i.test(errMsg)) {
                done(false, "相册权限未开启，请在系统设置中授权保存图片");
              } else {
                done(false, "保存失败，请稍后重试");
              }
            },
          });
        };
        if (/^data:image\//i.test(url)) {
          const canvas = lastRenderedPosterCanvas;
          if (sdk.canvasToTempFilePath && canvas) {
            sdk.canvasToTempFilePath({
              canvas,
              fileType: "png",
              success: (res) => doSave(res.tempFilePath),
              fail: () => done(false, "战报图片导出失败"),
            });
            return;
          }
        }
        doSave(url);
        return;
      }
      // Web browser download fallback.
      try {
        if (typeof document !== "undefined" && typeof document.createElement === "function") {
          const a = document.createElement("a");
          a.href = url;
          a.download = "starfield_drill_report.png";
          a.style.display = "none";
          if (document.body && typeof document.body.appendChild === "function") {
            document.body.appendChild(a);
            a.click();
            document.body.removeChild(a);
          } else {
            a.click();
          }
          done(true, "战报海报已导出为 starfield_drill_report.png");
          return;
        }
      } catch (_) {}
      done(true, "战报海报已生成");
    }

    function shareChallenge(title, query, imageUrl) {
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      const safeTitle = String(title || "沧茫星穹 · 星港战术演习");
      const safeQuery = String(query || "");
      const safeImg = String(imageUrl || "");
      if (sdk && typeof sdk.shareAppMessage === "function") {
        try {
          sdk.shareAppMessage({ title: safeTitle, query: safeQuery, imageUrl: safeImg });
        } catch (_) {}
        if (g) g.__esLastShare = { platform: runtime.platform, title: safeTitle, query: safeQuery, imageUrl: safeImg };
        return true;
      }
      // Web fallback: construct shareable URL with ?invite=... and copy to clipboard.
      let shareUrl = "";
      try {
        if (typeof location !== "undefined" && location.href) {
          const base = location.href.split("?")[0].split("#")[0];
          shareUrl = safeQuery ? (base + "?" + safeQuery) : base;
        }
      } catch (_) {}
      if (g) g.__esLastShare = { platform: "web", title: safeTitle, query: safeQuery, imageUrl: safeImg, url: shareUrl };
      try {
        if (typeof navigator !== "undefined" && navigator.clipboard && typeof navigator.clipboard.writeText === "function" && shareUrl) {
          navigator.clipboard.writeText(shareUrl).catch(() => {});
        }
      } catch (_) {}
      return true;
    }

    // Wire launch & onShow invite capture + global hooks.
    {
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      if (g) {
        g.__esShareChallenge = shareChallenge;
        g.__esRenderDrillPoster = renderDrillPoster;
        g.__esSaveDrillPoster = saveDrillPoster;
        g.__esReceiveShareInvite = (token) => handleInviteQuery({ invite: token });
        g.__esFlushPendingInvite = flushPendingInvite;
      }
      if (sdk) {
        if (typeof sdk.getLaunchOptionsSync === "function") {
          try {
            const opts = sdk.getLaunchOptionsSync();
            if (opts && opts.query) handleInviteQuery(opts.query);
          } catch (_) {}
        }
        if (typeof sdk.onShow === "function") {
          try {
            sdk.onShow((res) => {
              if (res && res.query) handleInviteQuery(res.query);
            });
          } catch (_) {}
        }
      } else if (typeof location !== "undefined" && location.search) {
        handleInviteQuery(location.search);
      }
    }

    return {
      platform: runtime.platform,
      adSlotNames: AD_SLOT_NAMES,
      lru,
      audio,
      unpackTarToFs,
      hydrateSaves: saveSync.hydrateSaves,
      flushSaves: saveSync.flushSaves,
      savesDir: saveSync.baseDir,
      openTextInput,
      isAdAvailable,
      showRewardedAd,
      shareChallenge,
      renderDrillPoster,
      saveDrillPoster,
      flushPendingInvite,
      instantiateWasm,
      getSystemInfo,
      createCanvas,
    };
  }

  return {
    platform: runtime.platform,
    AD_SLOT_NAMES,
    unpackTarToFs,
    createBridge,
  };
});
