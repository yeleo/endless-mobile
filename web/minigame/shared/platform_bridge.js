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

  function extractVersionedCacheKey(url, fallbackName) {
    if (typeof url === "string" && url) {
      const m = url.match(/([^/?#]+)(\?[^#]*)?$/);
      if (m && m[1]) {
        const q = m[2] || "";
        const vm = q.match(/[?&]v=([a-zA-Z0-9._-]+)/);
        if (vm) return m[1] + "?v=" + vm[1];
        if (q) return m[1] + q;
        return m[1];
      }
    }
    return fallbackName || "";
  }

  const DOWNLOAD_MAX_CONCURRENT = 5; // Stay well under WeChat's 10 concurrent downloadFile limit
  const DOWNLOAD_MAX_RETRIES = 2;
  const DOWNLOAD_RETRY_DELAYS_MS = [400, 1200];

  function createDownloadScheduler(sdk) {
    const queue = [];
    let active = 0;
    const stats = {
      active: 0,
      maxActive: 0,
      queued: 0,
      maxConcurrent: DOWNLOAD_MAX_CONCURRENT,
      totalStarted: 0,
      totalCompleted: 0,
      totalRetries: 0,
      totalFailed: 0,
    };

    function syncStats() {
      stats.active = active;
      stats.queued = queue.length;
    }

    function isRetryableStatus(code) {
      return code === 0 || code === 408 || code === 429 || (code >= 500 && code < 600);
    }

    function pump() {
      while (active < DOWNLOAD_MAX_CONCURRENT && queue.length > 0) {
        const job = queue.shift();
        startJob(job);
      }
      syncStats();
    }

    function startJob(job) {
      active += 1;
      stats.totalStarted += 1;
      if (active > stats.maxActive) stats.maxActive = active;
      syncStats();

      let finished = false;
      const done = (err, res) => {
        if (finished) return;
        finished = true;
        active = Math.max(0, active - 1);
        syncStats();

        if (!err) {
          stats.totalCompleted += 1;
          job.resolve(res);
          pump();
          return;
        }
        const retryable = err && err.nonRetryable ? false : true;
        if (retryable && job.attempt < DOWNLOAD_MAX_RETRIES) {
          const delay = DOWNLOAD_RETRY_DELAYS_MS[job.attempt] || 1200;
          job.attempt += 1;
          stats.totalRetries += 1;
          pump();
          setTimeout(() => {
            queue.push(job);
            pump();
          }, delay);
          return;
        }
        stats.totalFailed += 1;
        job.reject(err);
        pump();
      };

      try {
        const task = sdk.downloadFile({
          url: job.url,
          filePath: job.filePath,
          success(res) {
            if (!res || res.statusCode !== 200) {
              const code = res ? Number(res.statusCode) : 0;
              const err = new Error("download failed: HTTP " + code);
              err.statusCode = code;
              err.nonRetryable = !isRetryableStatus(code);
              done(err);
              return;
            }
            done(null, res);
          },
          fail(err) {
            done(err || new Error("download failed"));
          },
        });
        if (task && typeof task.onProgressUpdate === "function" && typeof job.onProgress === "function") {
          try {
            task.onProgressUpdate((p) => {
              try { job.onProgress(p); } catch (_) {}
            });
          } catch (_) {}
        }
      } catch (err) {
        done(err);
      }
    }

    return {
      enqueue(url, filePath, onProgress) {
        return new Promise((resolve, reject) => {
          queue.push({ url, filePath, onProgress, attempt: 0, resolve, reject });
          pump();
        });
      },
      getStats() {
        syncStats();
        return Object.assign({}, stats);
      },
    };
  }

  function createLruCache(sdk, maxBytes) {
    const INDEX_KEY = "es_lru_index_v1";
    const FLUSH_DEBOUNCE_MS = 1500;
    const cacheDir = sdk && sdk.env && sdk.env.USER_DATA_PATH ? sdk.env.USER_DATA_PATH + "/es_cache" : "";
    const fs = sdk && typeof sdk.getFileSystemManager === "function" ? sdk.getFileSystemManager() : null;
    const scheduler = sdk && typeof sdk.downloadFile === "function" ? createDownloadScheduler(sdk) : null;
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

    function flushIndexNow(syncMode) {
      if (flushTimer !== null) {
        clearTimeout(flushTimer);
        flushTimer = null;
      }
      if (!dirty || !sdk || !indexCache) return;
      dirty = false;
      try {
        if (!syncMode && typeof sdk.setStorage === "function") {
          sdk.setStorage({ key: INDEX_KEY, data: indexCache });
        } else {
          sdk.setStorageSync(INDEX_KEY, indexCache);
        }
      } catch (_) {}
    }

    function saveIndex(index) {
      indexCache = index;
      dirty = true;
      if (!sdk) return;
      if (flushTimer === null) {
        flushTimer = setTimeout(() => flushIndexNow(false), FLUSH_DEBOUNCE_MS);
      }
    }

    let cacheDirReady = false;
    function ensureDir() {
      if (cacheDirReady || !fs || !cacheDir) return;
      try {
        fs.accessSync(cacheDir);
        cacheDirReady = true;
      } catch (_) {
        try {
          fs.mkdirSync(cacheDir, true);
          cacheDirReady = true;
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
          if (typeof fs.unlink === "function") {
            try { fs.unlink({ filePath: target, success() {}, fail() {} }); } catch (_) {}
          } else {
            try { fs.unlinkSync(target); } catch (_) {}
          }
        }
        delete index[e.key];
        total -= e.size;
      }
    }

    return {
      maxBytes,
      cacheDir,
      flush: flushIndexNow,
      getDownloadStats() {
        return scheduler ? scheduler.getStats() : {
          active: 0, maxActive: 0, queued: 0, maxConcurrent: DOWNLOAD_MAX_CONCURRENT,
          totalStarted: 0, totalCompleted: 0, totalRetries: 0, totalFailed: 0,
        };
      },
      safeName(key) {
        return String(key || "").replace(/[^a-zA-Z0-9._-]/g, "_");
      },
      setBatchEntry(key, destPath, size) {
        if (!key || !destPath) return;
        const index = loadIndex();
        index[key] = { path: destPath, size: size || 0, ts: Date.now() };
        dirty = true;
      },
      evictNow() {
        const index = loadIndex();
        evictIfNeeded(index, 0);
        dirty = true;
      },
      deleteFile(targetPath) {
        if (!fs || !targetPath) return;
        if (typeof fs.unlink === "function") {
          try { fs.unlink({ filePath: targetPath, success() {}, fail() {} }); } catch (_) {}
        } else {
          try { fs.unlinkSync(targetPath); } catch (_) {}
        }
      },
      remove(key) {
        const index = loadIndex();
        if (index[key]) {
          delete index[key];
          saveIndex(index);
        }
      },
      prunePrefix(baseName, keepKey) {
        if (!baseName) return 0;
        const index = loadIndex();
        const keys = Object.keys(index);
        let removed = 0;
        for (let i = 0; i < keys.length; i++) {
          const k = keys[i];
          if (k === keepKey) continue;
          if (k === baseName || k.startsWith(baseName + "?")) {
            const target = index[k] && index[k].path;
            if (fs && target) {
              if (typeof fs.unlink === "function") {
                try { fs.unlink({ filePath: target, success() {}, fail() {} }); } catch (_) {}
              } else {
                try { fs.unlinkSync(target); } catch (_) {}
              }
            }
            delete index[k];
            removed++;
          }
        }
        if (removed > 0) saveIndex(index);
        return removed;
      },
      get(key) {
        const index = loadIndex();
        const entry = index[key];
        if (!entry) return null;
        // Trust in-memory LRU index on hot path (zero fs.accessSync stalls).
        // Missing files are pruned automatically when async fs.readFile reports ENOENT.
        const now = Date.now();
        if (!entry.ts || (now - entry.ts) > 5000) {
          entry.ts = now;
          saveIndex(index);
        }
        return entry.path;
      },
      fetch(key, url, expectedBytes, onProgress) {
        const cached = this.get(key);
        if (cached) {
          if (typeof onProgress === "function") {
            try { onProgress({ progress: 100, totalBytesWritten: expectedBytes || 0, totalBytesExpectedToWrite: expectedBytes || 0, cached: true }); } catch (_) {}
          }
          return Promise.resolve(cached);
        }
        if (!sdk || !fs || !cacheDir) {
          return Promise.resolve(url);
        }
        ensureDir();
        const safeName = key.replace(/[^a-zA-Z0-9._-]/g, "_");
        const destPath = cacheDir + "/" + safeName;
        return scheduler.enqueue(url, destPath, onProgress).then((res) => {
          const index = loadIndex();
          const initialSize = expectedBytes || (res && res.totalBytesWritten) || 0;
          evictIfNeeded(index, initialSize);
          index[key] = { path: destPath, size: initialSize, ts: Date.now() };
          saveIndex(index);
          if (!initialSize && typeof fs.stat === "function") {
            try {
              fs.stat({
                path: destPath,
                success(stRes) {
                  const st = stRes && stRes.stats ? stRes.stats : stRes;
                  if (st && typeof st.size === "number" && st.size > 0) {
                    const curIdx = loadIndex();
                    if (curIdx[key] && curIdx[key].path === destPath) {
                      curIdx[key].size = st.size;
                      evictIfNeeded(curIdx, 0);
                      saveIndex(curIdx);
                    }
                  }
                },
                fail() {},
              });
            } catch (_) {}
          } else if (!initialSize && typeof fs.statSync === "function") {
            try {
              const st = fs.statSync(destPath);
              if (st && typeof st.size === "number") {
                index[key].size = st.size;
                evictIfNeeded(index, 0);
                saveIndex(index);
              }
            } catch (_) {}
          }
          return destPath;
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

  // Unpack POSIX ustar starter.tar directly into USER_DATA_PATH/es_cache/
  // and register all entries in the LRU index with a single batch flush.
  function unpackStarterTarToLru(arrayBuffer, sdk, lru, onProgress) {
    if (!arrayBuffer || !sdk || !lru || !lru.cacheDir || typeof sdk.getFileSystemManager !== "function") {
      return Promise.resolve(0);
    }
    const fs = sdk.getFileSystemManager();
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

    const entries = [];
    let offset = 0;
    while (offset + 512 <= bytes.length) {
      if (bytes[offset] === 0) break;
      const name = readStr(offset, 100);
      const sizeStr = readStr(offset + 124, 12).trim();
      const typeFlag = bytes[offset + 156];
      const prefix = readStr(offset + 345, 155);
      const size = sizeStr ? parseInt(sizeStr, 8) : 0;
      const fullName = (prefix ? prefix + "/" + name : name).replace(/^\.\/+/, "").replace(/^\/+/, "");
      offset += 512;

      if (fullName && (typeFlag === 0 || typeFlag === 48 /* '0' regular file */) && !fullName.endsWith("/")) {
        entries.push({ key: fullName, offset, size });
      }
      offset += Math.ceil(size / 512) * 512;
    }

    if (entries.length === 0) return Promise.resolve(0);
    try { fs.accessSync(lru.cacheDir); } catch (_) {
      try { fs.mkdirSync(lru.cacheDir, true); } catch (__) {}
    }

    const total = entries.length;
    let done = 0;
    let written = 0;
    let idx = 0;
    const WRITE_CONCURRENCY = 12;

    const writeOne = (ent) => {
      const safeName = lru.safeName ? lru.safeName(ent.key) : ent.key.replace(/[^a-zA-Z0-9._-]/g, "_");
      const destPath = lru.cacheDir + "/" + safeName;
      const sliceAb = bytes.buffer.slice(bytes.byteOffset + ent.offset, bytes.byteOffset + ent.offset + ent.size);
      if (typeof fs.writeFile === "function") {
        return new Promise((resolve) => {
          fs.writeFile({
            filePath: destPath,
            data: sliceAb,
            success() {
              lru.setBatchEntry(ent.key, destPath, ent.size);
              written++;
              resolve();
            },
            fail() { resolve(); },
          });
        });
      }
      try {
        fs.writeFileSync(destPath, sliceAb);
        lru.setBatchEntry(ent.key, destPath, ent.size);
        written++;
      } catch (_) {}
      return Promise.resolve();
    };

    const worker = async () => {
      while (idx < total) {
        const ent = entries[idx++];
        await writeOne(ent);
        done++;
        if (typeof onProgress === "function" && (done === total || (done % 16) === 0)) {
          try { onProgress(done, total); } catch (_) {}
        }
      }
    };

    const workers = [];
    const n = Math.min(WRITE_CONCURRENCY, total);
    for (let i = 0; i < n; i++) workers.push(worker());
    return Promise.all(workers).then(() => {
      if (typeof lru.evictNow === "function") lru.evictNow();
      if (typeof lru.flush === "function") lru.flush(true);
      return written;
    });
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

    const ensuredHostDirs = new Set();
    function ensureHostDir(dir) {
      if (!fs || !dir || ensuredHostDirs.has(dir)) return;
      try {
        fs.accessSync(dir);
        ensuredHostDirs.add(dir);
      } catch (_) {
        try {
          fs.mkdirSync(dir, true);
          ensuredHostDirs.add(dir);
        } catch (__) {}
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

    const asyncQueue = [];
    let asyncDraining = false;
    // Monotonic generation lock: prevents stale async gameplay writes from ever
    // overwriting newer saves committed by synchronous wx.onHide flushSaves(FS, true).
    let syncEpoch = 0;
    const pathVersion = new Map();

    function nextPathVersion(mp) {
      const v = (pathVersion.get(mp) || 0) + 1;
      pathVersion.set(mp, v);
      return v;
    }

    function drainAsyncQueue() {
      if (asyncDraining || !fs) return;
      if (asyncQueue.length === 0) return;
      asyncDraining = true;
      const item = asyncQueue.shift();
      const finish = () => {
        asyncDraining = false;
        if (asyncQueue.length > 0) {
          setTimeout(drainAsyncQueue, 0);
        }
      };
      // Discard superseded operations immediately.
      if (item.epoch !== syncEpoch || item.version !== pathVersion.get(item.memPath)) {
        finish();
        return;
      }
      try {
        if (item.op === "write") {
          if (typeof fs.writeFile === "function") {
            fs.writeFile({
              filePath: item.hostPath,
              data: item.ab,
              success: () => { finish(); },
              fail: () => {
                // Allow retry only if this write is still the latest version.
                if (item.epoch === syncEpoch && item.version === pathVersion.get(item.memPath)) {
                  const cur = syncedMeta.get(item.memPath);
                  if (cur && cur.hash === item.hash) syncedMeta.delete(item.memPath);
                }
                finish();
              },
            });
            return;
          }
          fs.writeFileSync(item.hostPath, item.ab);
        } else if (item.op === "unlink") {
          if (typeof fs.unlink === "function") {
            fs.unlink({
              filePath: item.hostPath,
              success: () => { finish(); },
              fail: () => { finish(); },
            });
            return;
          }
          try { fs.unlinkSync(item.hostPath); } catch (_) {}
        }
      } catch (_) {}
      finish();
    }

    function flushSaves(FS, syncMode) {
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      const fsApi = FS || (g && g.Module && g.Module.FS);
      if (!fsApi || !fs || !baseDir) return 0;
      const doSync = Boolean(syncMode);
      if (doSync) {
        // Invalidate any in-flight async writes immediately so they cannot overwrite sync commits.
        syncEpoch += 1;
      }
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
              const version = nextPathVersion(mp);
              if (doSync) {
                for (let i = asyncQueue.length - 1; i >= 0; i--) {
                  if (asyncQueue[i].memPath === mp) asyncQueue.splice(i, 1);
                }
                fs.writeFileSync(hp, ab);
              } else {
                // Replace any stale queued write for the same memPath.
                for (let i = asyncQueue.length - 1; i >= 0; i--) {
                  if (asyncQueue[i].memPath === mp) asyncQueue.splice(i, 1);
                }
                asyncQueue.push({ op: "write", memPath: mp, hostPath: hp, ab, size: data.length, hash, epoch: syncEpoch, version });
              }
              syncedMeta.set(mp, { hostPath: hp, size: data.length, hash, version });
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
            const version = nextPathVersion(mp);
            if (doSync) {
              for (let i = asyncQueue.length - 1; i >= 0; i--) {
                if (asyncQueue[i].memPath === mp) asyncQueue.splice(i, 1);
              }
              try { fs.unlinkSync(meta.hostPath); } catch (_) {}
            } else {
              for (let i = asyncQueue.length - 1; i >= 0; i--) {
                if (asyncQueue[i].memPath === mp) asyncQueue.splice(i, 1);
              }
              asyncQueue.push({ op: "unlink", memPath: mp, hostPath: meta.hostPath, epoch: syncEpoch, version });
            }
          }
          syncedMeta.delete(mp);
        }
      }
      if (doSync) {
        // Flush any remaining queued items synchronously before backgrounding.
        while (asyncQueue.length > 0) {
          const item = asyncQueue.shift();
          try {
            if (item.op === "write") fs.writeFileSync(item.hostPath, item.ab);
            else if (item.op === "unlink") fs.unlinkSync(item.hostPath);
          } catch (_) {}
        }
      } else if (asyncQueue.length > 0 && !asyncDraining) {
        setTimeout(drainAsyncQueue, 0);
      }
      return written;
    }

    return {
      hydrateSaves,
      flushSaves,
      baseDir,
      getSyncEpoch: () => syncEpoch,
      getPendingCount: () => asyncQueue.length,
    };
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
      const g = typeof globalThis !== "undefined" ? globalThis : (typeof window !== "undefined" ? window : null);
      const finish = (ok) => {
        if (settled) return;
        settled = true;
        adInFlight = false;
        if (g && g.__esAudioBridge && typeof g.__esAudioBridge.resumeAll === "function") {
          try { g.__esAudioBridge.resumeAll(); } catch (_) {}
        }
        if (typeof onResult === "function") onResult(Boolean(ok));
      };
      if (adInFlight) {
        if (typeof onResult === "function") onResult(false);
        return;
      }
      adInFlight = true;
      if (g && typeof g.__esCancelActiveTouches === "function") {
        try { g.__esCancelActiveTouches(); } catch (_) {}
      }
      if (g && g.__esAudioBridge && typeof g.__esAudioBridge.pauseAll === "function") {
        try { g.__esAudioBridge.pauseAll(); } catch (_) {}
      }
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

    function verifyInstantiatedAbi(wasmModule, imports, resolvedPath, sha8) {
      if (!wasmModule || !runtime.wasmApi || typeof runtime.wasmApi.Module !== "function") {
        // Still try global WebAssembly.Module.imports if available.
      }
      const modCtor = (runtime.wasmApi && runtime.wasmApi.Module) || (typeof WebAssembly !== "undefined" ? WebAssembly.Module : null);
      if (!modCtor || typeof modCtor.imports !== "function") return 0;
      let requiredImports = null;
      try {
        requiredImports = modCtor.imports(wasmModule);
      } catch (_) {
        return 0;
      }
      if (!Array.isArray(requiredImports)) return 0;
      const missing = [];
      for (let i = 0; i < requiredImports.length; i++) {
        const entry = requiredImports[i];
        if (!entry || !entry.module || !entry.name) continue;
        const modObj = imports && imports[entry.module];
        if (!modObj || !(entry.name in modObj) || typeof modObj[entry.name] === "undefined") {
          missing.push(entry.module + "." + entry.name);
          if (missing.length >= 8) break;
        }
      }
      if (missing.length > 0) {
        const msg = "[ES-Wasm] ABI mismatch path=" + resolvedPath + " sha8=" + (sha8 || "unknown") + " missing=" + missing.join(",");
        console.error(msg);
        throw new Error(msg);
      }
      return requiredImports.length;
    }

    function instantiateWasm(wasmPath, imports, receiveInstance) {
      const resolvedPath = wasmPath || cfg.wasmPath || "wasm/endless-sky-web.wasm.br";
      const sha8 = cfg.wasmSha8 || ((String(resolvedPath).match(/\.([0-9a-f]{8})\.wasm\.br$/i) || [])[1] || "");
      const onInstantiated = (res) => {
        const importCount = verifyInstantiatedAbi(res.module, imports, resolvedPath, sha8);
        const exportsObj = (res.instance && res.instance.exports) || {};
        const exportCount = Object.keys(exportsObj).length;
        console.log("[ES-Wasm] path=" + resolvedPath + " sha8=" + (sha8 || "none") + " imports=" + importCount + " exports=" + exportCount);
        receiveInstance(res.instance, res.module);
        return exportsObj;
      };
      const onError = (err) => {
        console.error("[ES-Wasm] instantiate failed path=" + resolvedPath + " sha8=" + (sha8 || "none"), err);
        throw err;
      };
      if (runtime.platform === "wechat" && runtime.wasmApi) {
        return runtime.wasmApi.instantiate(resolvedPath, imports).then(onInstantiated, onError);
      }
      if (runtime.platform === "douyin" && runtime.wasmApi && typeof runtime.wasmApi.instantiate === "function") {
        return runtime.wasmApi.instantiate(resolvedPath, imports).then(onInstantiated, onError);
      }
      return fetch(resolvedPath)
        .then((res) => res.arrayBuffer())
        .then((buf) => WebAssembly.instantiate(buf, imports))
        .then(onInstantiated, onError);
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

    // Native WeChat top-right capsule share menu (no in-game popups or invite tokens).
    if (sdk && typeof sdk.showShareMenu === "function") {
      try {
        sdk.showShareMenu({ withShareTicket: false, menus: ["shareAppMessage", "shareTimeline"] });
      } catch (_) {}
    }
    const shareMeta = () => ({ title: "《沧茫星穹》——星际贸易与舰队沙盒" });
    if (sdk && typeof sdk.onShareAppMessage === "function") {
      try { sdk.onShareAppMessage(shareMeta); } catch (_) {}
    }
    if (sdk && typeof sdk.onShareTimeline === "function") {
      try { sdk.onShareTimeline(shareMeta); } catch (_) {}
    }

    return {
      platform: runtime.platform,
      adSlotNames: AD_SLOT_NAMES,
      lru,
      extractVersionedCacheKey,
      audio,
      unpackTarToFs,
      unpackStarterTarToLru: (ab, onProgress) => unpackStarterTarToLru(ab, sdk, lru, onProgress),
      getDownloadStats: () => lru.getDownloadStats(),
      hydrateSaves: saveSync.hydrateSaves,
      flushSaves: saveSync.flushSaves,
      savesDir: saveSync.baseDir,
      openTextInput,
      isAdAvailable,
      showRewardedAd,
      instantiateWasm,
      getSystemInfo,
      createCanvas,
    };
  }

  return {
    platform: runtime.platform,
    AD_SLOT_NAMES,
    extractVersionedCacheKey,
    unpackTarToFs,
    unpackStarterTarToLru,
    DOWNLOAD_MAX_CONCURRENT,
    DOWNLOAD_MAX_RETRIES,
    DOWNLOAD_RETRY_DELAYS_MS,
    createBridge,
  };
});
