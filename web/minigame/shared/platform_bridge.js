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
              FS.writeFile(mp, new Uint8Array(data));
              count++;
            } catch (_) {}
          }
        }
      }
      walk(baseDir, "/saves");
      return count;
    }

    function flushSaves(FS) {
      if (!FS || !fs || !baseDir) return 0;
      ensureHostDir(baseDir);
      let count = 0;
      function walk(memDir, hostDir) {
        let names = [];
        try { names = FS.readdir(memDir) || []; } catch (_) { return; }
        for (const n of names) {
          if (!n || n === "." || n === "..") continue;
          const mp = memDir + "/" + n;
          const hp = hostDir + "/" + n;
          let st = null;
          try { st = FS.stat(mp); } catch (_) { continue; }
          if (st && typeof FS.isDir === "function" && FS.isDir(st.mode)) {
            ensureHostDir(hp);
            walk(mp, hp);
          } else {
            try {
              const data = FS.readFile(mp);
              const ab = data.buffer.slice(data.byteOffset, data.byteOffset + data.byteLength);
              fs.writeFileSync(hp, ab);
              count++;
            } catch (_) {}
          }
        }
      }
      walk("/saves", baseDir);
      return count;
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

    function showRewardedAd(slotId, onResult) {
      const finish = (ok) => {
        if (typeof onResult === "function") onResult(Boolean(ok));
      };
      if (isMockAdEnabled()) {
        const slotName = AD_SLOT_NAMES[slotId] || String(slotId);
        const stats = ensureAdStats();
        if (stats) stats.calls.push({ slot: slotName, slotId, ts: Date.now() });
        setTimeout(() => {
          if (stats) stats.granted += 1;
          finish(true);
        }, 150);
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

    // Unified Quantum Cloud Sync (量子黑匣子 / Tencent Cloud COS Presigned URL) bridge.
    function createCloudBridge() {
      const MOCK_KEY = "es_mock_cos_v1";
      const MAX_SAVE_BYTES = 1024 * 1024;
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);

      function isMockCloudEnabled() {
        if (runtime.platform !== "web") return false;
        if (g && g.__esMockCloud === true) return true;
        try {
          if (typeof window !== "undefined" && window.location && window.location.search) {
            return /[?&]mock_cloud=1(?:&|$)/.test(window.location.search);
          }
        } catch (_) {}
        return false;
      }

      function bytesToBase64(bytes) {
        if (typeof btoa === "function") {
          let bin = "";
          const chunk = 0x8000;
          for (let i = 0; i < bytes.length; i += chunk) {
            bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
          }
          return btoa(bin);
        }
        return "";
      }

      function base64ToBytes(b64) {
        if (typeof atob === "function") {
          const bin = atob(b64);
          const out = new Uint8Array(bin.length);
          for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
          return out;
        }
        return new Uint8Array(0);
      }

      async function gzipEncode(utf8Text) {
        const enc = new TextEncoder();
        const raw = enc.encode(utf8Text);
        if (typeof CompressionStream === "function") {
          try {
            const cs = new CompressionStream("gzip");
            const writer = cs.writable.getWriter();
            writer.write(raw);
            writer.close();
            const buf = await new Response(cs.readable).arrayBuffer();
            return { bytes: new Uint8Array(buf), compressed: true };
          } catch (_) {}
        }
        return { bytes: raw, compressed: false };
      }

      async function gzipDecode(bytes, compressed) {
        const dec = new TextDecoder("utf-8");
        if (compressed && typeof DecompressionStream === "function") {
          try {
            const ds = new DecompressionStream("gzip");
            const writer = ds.writable.getWriter();
            writer.write(bytes);
            writer.close();
            const buf = await new Response(ds.readable).arrayBuffer();
            return dec.decode(buf);
          } catch (_) {}
        }
        return dec.decode(bytes);
      }

      function defaultMockState() {
        return {
          auth: {
            loggedIn: false,
            provider: "guest",
            username: "",
            uid: "",
            hasBoundAccount: false,
          },
          token: "",
          slots: [
            { slotIndex: 0, unlocked: true, pilotName: "", flagship: "", system: "", credits: 0, playTime: 0, updatedAt: "", sizeBytes: 0, fileName: "", compressed: false, payloadB64: "" },
            { slotIndex: 1, unlocked: false, pilotName: "", flagship: "", system: "", credits: 0, playTime: 0, updatedAt: "", sizeBytes: 0, fileName: "", compressed: false, payloadB64: "" },
            { slotIndex: 2, unlocked: false, pilotName: "", flagship: "", system: "", credits: 0, playTime: 0, updatedAt: "", sizeBytes: 0, fileName: "", compressed: false, payloadB64: "" },
          ],
          users: {},
        };
      }

      function loadMockState() {
        try {
          if (typeof localStorage !== "undefined") {
            const raw = localStorage.getItem(MOCK_KEY);
            if (raw) {
              const parsed = JSON.parse(raw);
              if (parsed && parsed.slots && parsed.slots.length === 3) return parsed;
            }
          }
        } catch (_) {}
        if (g && g.__esMockCosMem) return g.__esMockCosMem;
        const st = defaultMockState();
        if (g) g.__esMockCosMem = st;
        return st;
      }

      function saveMockState(st) {
        if (g) g.__esMockCosMem = st;
        try {
          if (typeof localStorage !== "undefined") {
            localStorage.setItem(MOCK_KEY, JSON.stringify(st));
          }
        } catch (_) {}
      }

      let cachedAuth = {
        loggedIn: runtime.platform === "wechat" || runtime.platform === "douyin",
        provider: runtime.platform === "wechat" ? "wechat" : (runtime.platform === "douyin" ? "douyin" : "guest"),
        username: "",
        uid: "",
        hasBoundAccount: false,
      };
      let authToken = cfg.cloudToken || "";

      function sanitizeSlot(s) {
        return {
          slotIndex: s.slotIndex,
          unlocked: Boolean(s.unlocked || s.slotIndex === 0),
          pilotName: s.pilotName || "",
          flagship: s.flagship || "",
          system: s.system || "",
          credits: Number(s.credits || 0),
          playTime: Number(s.playTime || 0),
          updatedAt: s.updatedAt || "",
          sizeBytes: Number(s.sizeBytes || 0),
          fileName: s.fileName || "",
        };
      }

      function isAvailable() {
        return isMockCloudEnabled() || Boolean(cfg.cloudApiBase);
      }

      function getAuthState() {
        if (isMockCloudEnabled()) {
          return Object.assign({}, loadMockState().auth);
        }
        return Object.assign({}, cachedAuth);
      }

      async function registerOrLogin(mode, username, password) {
        const u = String(username || "").trim();
        const p = String(password || "");
        if (!u || !p) {
          return { ok: false, message: "请输入有效的用户名与密码", auth: getAuthState() };
        }
        if (isMockCloudEnabled()) {
          const st = loadMockState();
          if (mode === "register") {
            st.users[u] = p;
            st.auth = { loggedIn: true, provider: "account", username: u, uid: "mock_" + u, hasBoundAccount: true };
            st.token = "mock_tok_" + u;
            saveMockState(st);
            return { ok: true, message: "模拟账号注册并登录成功：" + u, auth: Object.assign({}, st.auth) };
          }
          if (mode === "bind") {
            st.users[u] = p;
            st.auth.loggedIn = true;
            st.auth.username = u;
            st.auth.hasBoundAccount = true;
            if (!st.auth.uid) st.auth.uid = "mock_" + u;
            saveMockState(st);
            return { ok: true, message: "已绑定跨端账号：" + u, auth: Object.assign({}, st.auth) };
          }
          if (st.users[u] && st.users[u] !== p) {
            return { ok: false, message: "密码错误，请重试", auth: Object.assign({}, st.auth) };
          }
          st.users[u] = p;
          st.auth = { loggedIn: true, provider: "account", username: u, uid: "mock_" + u, hasBoundAccount: true };
          st.token = "mock_tok_" + u;
          saveMockState(st);
          return { ok: true, message: "模拟账号登录成功：" + u, auth: Object.assign({}, st.auth) };
        }
        if (!cfg.cloudApiBase) {
          return { ok: false, message: "云端服务地址未配置", auth: getAuthState() };
        }
        const endpoint = mode === "register" ? "/api/auth/register" : (mode === "bind" ? "/api/auth/bind" : "/api/auth/login");
        const headers = { "Content-Type": "application/json" };
        if (authToken) headers["Authorization"] = "Bearer " + authToken;
        const res = await httpRequest(sdk, {
          url: cfg.cloudApiBase.replace(/\/+$/, "") + endpoint,
          method: "POST",
          headers,
          body: JSON.stringify({ username: u, password: p }),
          responseType: "json",
        });
        if (res.status < 200 || res.status >= 300 || !res.data) {
          return { ok: false, message: "云端认证失败（HTTP " + res.status + "）", auth: getAuthState() };
        }
        authToken = res.data.token || authToken;
        cachedAuth = {
          loggedIn: true,
          provider: res.data.provider || "account",
          username: res.data.username || u,
          uid: res.data.uid || "",
          hasBoundAccount: true,
        };
        return { ok: true, message: "认证成功", auth: Object.assign({}, cachedAuth) };
      }

      async function listSlots() {
        if (isMockCloudEnabled()) {
          const st = loadMockState();
          return { ok: true, slots: st.slots.map(sanitizeSlot), auth: Object.assign({}, st.auth) };
        }
        if (!cfg.cloudApiBase) {
          return { ok: false, message: "云端服务未配置", slots: [] };
        }
        const headers = {};
        if (authToken) headers["Authorization"] = "Bearer " + authToken;
        const res = await httpRequest(sdk, {
          url: cfg.cloudApiBase.replace(/\/+$/, "") + "/api/cloud/slots",
          method: "GET",
          headers,
          responseType: "json",
        });
        if (res.status < 200 || res.status >= 300 || !res.data) {
          return { ok: false, message: "拉取槽位列表失败（HTTP " + res.status + "）", slots: [] };
        }
        return { ok: true, slots: (res.data.slots || []).map(sanitizeSlot), auth: getAuthState() };
      }

      async function unlockSlot(slotIndex) {
        if (isMockCloudEnabled()) {
          const st = loadMockState();
          if (slotIndex >= 0 && slotIndex < st.slots.length) {
            st.slots[slotIndex].unlocked = true;
            saveMockState(st);
          }
          return { ok: true, message: "已永久解锁云槽位 " + (slotIndex + 1) };
        }
        if (!cfg.cloudApiBase) return { ok: false, message: "云端服务未配置" };
        const headers = { "Content-Type": "application/json" };
        if (authToken) headers["Authorization"] = "Bearer " + authToken;
        const res = await httpRequest(sdk, {
          url: cfg.cloudApiBase.replace(/\/+$/, "") + "/api/cloud/unlock-slot",
          method: "POST",
          headers,
          body: JSON.stringify({ slotIndex }),
          responseType: "json",
        });
        return { ok: res.status >= 200 && res.status < 300, message: res.status >= 200 && res.status < 300 ? "已解锁" : "解锁失败" };
      }

      async function uploadSlot(slotIndex, pilotFileName, rawUtf8Text, meta) {
        const auth = getAuthState();
        if (!auth.loggedIn) {
          return { ok: false, message: "游客状态无法上传云端存档，请先登录或注册跨端账号。" };
        }
        if (slotIndex < 0 || slotIndex > 2) {
          return { ok: false, message: "无效的云槽位编号" };
        }
        const encoded = await gzipEncode(String(rawUtf8Text || ""));
        if (encoded.bytes.byteLength <= 0 || encoded.bytes.byteLength > MAX_SAVE_BYTES) {
          return { ok: false, message: "存档体积超出 1 MB 上限" };
        }
        const nowIso = new Date().toISOString().replace("T", " ").slice(0, 19);
        const m = meta || {};
        if (isMockCloudEnabled()) {
          const st = loadMockState();
          const slot = st.slots[slotIndex];
          if (!slot.unlocked && slotIndex !== 0) {
            return { ok: false, message: "该云槽位尚未解锁" };
          }
          slot.pilotName = m.pilotName || "";
          slot.flagship = m.flagship || "";
          slot.system = m.system || "";
          slot.credits = Number(m.credits || 0);
          slot.playTime = Number(m.playTime || 0);
          slot.updatedAt = m.updatedAt || nowIso;
          slot.sizeBytes = encoded.bytes.byteLength;
          slot.fileName = pilotFileName || (slot.pilotName + ".txt");
          slot.compressed = encoded.compressed;
          slot.payloadB64 = bytesToBase64(encoded.bytes);
          saveMockState(st);
          return { ok: true, message: "已压制 .sav.gz 并上传至云槽位 " + (slotIndex + 1) + "（" + slot.sizeBytes + " B）", slot: sanitizeSlot(slot) };
        }
        if (!cfg.cloudApiBase) return { ok: false, message: "云端服务未配置" };
        const base = cfg.cloudApiBase.replace(/\/+$/, "");
        const headers = { "Content-Type": "application/json" };
        if (authToken) headers["Authorization"] = "Bearer " + authToken;
        const presign = await httpRequest(sdk, {
          url: base + "/api/cloud/presign-put",
          method: "POST",
          headers,
          body: JSON.stringify({ slotIndex, sizeBytes: encoded.bytes.byteLength, fileName: pilotFileName }),
          responseType: "json",
        });
        if (presign.status < 200 || presign.status >= 300 || !presign.data || !presign.data.putUrl) {
          return { ok: false, message: "获取 COS 预签名上传链接失败" };
        }
        await uploadCloudSave(presign.data.putUrl, encoded.bytes);
        await httpRequest(sdk, {
          url: base + "/api/cloud/commit",
          method: "POST",
          headers,
          body: JSON.stringify({ slotIndex, fileName: pilotFileName, sizeBytes: encoded.bytes.byteLength, meta: m }),
          responseType: "json",
        });
        return { ok: true, message: "云端同步上传完成" };
      }

      async function downloadSlot(slotIndex) {
        const auth = getAuthState();
        if (!auth.loggedIn) {
          return { ok: false, message: "游客状态无法拉取云端存档，请先登录。" };
        }
        if (isMockCloudEnabled()) {
          const st = loadMockState();
          const slot = st.slots[slotIndex];
          if (!slot || !slot.payloadB64) {
            return { ok: false, message: "该云槽位暂无存档" };
          }
          const bytes = base64ToBytes(slot.payloadB64);
          const text = await gzipDecode(bytes, Boolean(slot.compressed));
          return { ok: true, message: "已从云槽位 " + (slotIndex + 1) + " 还原存档", fileName: slot.fileName, text, meta: sanitizeSlot(slot) };
        }
        if (!cfg.cloudApiBase) return { ok: false, message: "云端服务未配置" };
        const base = cfg.cloudApiBase.replace(/\/+$/, "");
        const headers = { "Content-Type": "application/json" };
        if (authToken) headers["Authorization"] = "Bearer " + authToken;
        const presign = await httpRequest(sdk, {
          url: base + "/api/cloud/presign-get",
          method: "POST",
          headers,
          body: JSON.stringify({ slotIndex }),
          responseType: "json",
        });
        if (presign.status < 200 || presign.status >= 300 || !presign.data || !presign.data.getUrl) {
          return { ok: false, message: "获取 COS 预签名下载链接失败" };
        }
        const bytes = await downloadCloudSave(presign.data.getUrl);
        const text = await gzipDecode(bytes, true);
        return { ok: true, message: "云端拉取成功", fileName: presign.data.fileName || "", text, meta: presign.data.meta || {} };
      }

      return {
        isAvailable,
        isMock: isMockCloudEnabled,
        getAuthState,
        registerOrLogin,
        listSlots,
        unlockSlot,
        uploadSlot,
        downloadSlot,
      };
    }

    const cloud = createCloudBridge();
    if (typeof globalThis !== "undefined") {
      globalThis.__esCloudBridge = cloud;
    } else if (typeof window !== "undefined") {
      window.__esCloudBridge = cloud;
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
      unpackTarToFs,
      hydrateSaves: saveSync.hydrateSaves,
      flushSaves: saveSync.flushSaves,
      savesDir: saveSync.baseDir,
      openTextInput,
      isAdAvailable,
      showRewardedAd,
      cloud,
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
    unpackTarToFs,
    createBridge,
  };
});
