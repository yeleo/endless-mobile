/**
 * CDN Asset Loader with deduplication, priority queue (L0 visible > L1 neighbor preload),
 * retry-once resilience, LRU cache tracking, and Emscripten VFS integration.
 */
(function (global) {
  'use strict';

  const DEFAULT_MAX_CACHE_BYTES = 180 * 1024 * 1024; // Douyin lowest-common-denominator LRU cap (180 MB)
  const MAX_CONCURRENT_L0 = 5; // Strict cap below WeChat's 10 concurrent downloadFile limit
  const MAX_CONCURRENT_L1 = 2;
  const RETRY_DELAYS_MS = [400, 1200];
  const DEFAULT_PREFETCH_MAX_BYTES = 4.2 * 1024 * 1024;

  // Curated first-flight starter pack definitions (ordered P0 -> P3).
  const STARTER_P0_SPRITES = [
    'ui/milky way',
    'ui/orbits and key',
    'ui/mission',
    'ui/mission empty',
    'star/g5',
    'star/g0',
    'star/k0',
    'planet/cloud6',
    'planet/rock6',
    'planet/rock13-b',
    'planet/gas14',
    'planet/ice7-b',
    'planet/gas16-b',
    'planet/ganymede',
    'planet/rock0',
    'planet/forest2',
    'planet/water0',
    'planet/earth',
    'land/water2',
    'ship/shuttle',
    'ship/heavy shuttle',
    'ship/star barge',
    'ship/sparrow',
    'ship/flivver',
    'ship/bounder',
    'thumbnail/shuttle',
    'thumbnail/heavy shuttle',
    'thumbnail/star barge',
    'thumbnail/sparrow',
    'thumbnail/flivver',
    'thumbnail/bounder',
  ];

  const STARTER_P1_SPRITES = [
    'effect/ion flare/tiny',
    'effect/ion flare/small',
    'effect/ion flare/medium',
    'effect/plasma flare/tiny',
    'effect/plasma flare/small',
    'effect/plasma flare/medium',
    'effect/atomic flare/tiny',
    'effect/atomic flare/small',
    'effect/atomic flare/medium',
    'effect/jump drive',
    'effect/spark',
    'effect/blaster impact',
    'effect/laser impact',
    'effect/explosion/tiny',
    'effect/explosion/small',
    'projectile/blaster',
    'projectile/heavy blaster',
    'projectile/mod blaster',
    'projectile/laser',
    'projectile/heavy laser',
    'projectile/particle beam',
  ];

  const STARTER_P2_SOUNDS = [
    'ui/click',
    'ui/click soft',
    'ui/buzz soft',
    'ui/fail',
    'ui/target',
    'takeoff',
    'landing',
    'hyperdrive',
    'jump in',
    'jump out',
    'ion tiny',
    'ion small',
    'ion medium',
    'plasma tiny',
    'plasma small',
    'plasma medium',
    'atomic tiny',
    'atomic small',
    'blaster',
    'heavy blaster',
    'laser',
    'explosion tiny',
    'explosion small',
    'explosion medium',
    'scan',
  ];

  const STARTER_P3_SPRITES = [
    'asteroid/small rock/spin',
    'asteroid/medium rock/spin',
    'asteroid/large rock/spin',
    'asteroid/small metal/spin',
    'asteroid/medium metal/spin',
    'asteroid/large metal/spin',
  ];

  function extractVersionedKey(url, fallbackName) {
    if (typeof url === 'string' && url) {
      const m = url.match(/([^/?#]+)(\?[^#]*)?$/);
      if (m && m[1]) {
        const q = m[2] || '';
        const vm = q.match(/[?&]v=([a-zA-Z0-9._-]+)/);
        if (vm) return m[1] + '?v=' + vm[1];
        if (q) return m[1] + q;
        return m[1];
      }
    }
    return fallbackName || '';
  }

  function mkdirp(fs, filePath) {
    const parts = filePath.split('/').filter(Boolean);
    parts.pop(); // remove filename
    let cur = '';
    for (const part of parts) {
      cur += '/' + part;
      try {
        fs.mkdir(cur);
      } catch (e) {
        // already exists
      }
    }
  }

  class CdnAssetLoader {
    constructor(options = {}) {
      this.baseUrl = (options.baseUrl || '').replace(/\/+$/, '');
      this.maxCacheBytes = options.maxCacheBytes || DEFAULT_MAX_CACHE_BYTES;
      this.manifest = null;
      this.lruIndex = new Map(); // relPath -> { url, size, lastAccess }
      this.totalCachedBytes = 0;

      // Streaming scheduler state
      this.queueL0 = []; // visible / immediate priority
      this.queueL1 = []; // 1-hop neighbor preload priority
      this.activeL0 = 0;
      this.activeL1 = 0;
      this.inFlight = new Set();
      this.completed = new Set();

      this.stats = {
        requests: 0,
        deduped: 0,
        completed: 0,
        failed: 0,
        bytes: 0,
        mb: 0,
        inFlight: 0,
        queuedL0: 0,
        queuedL1: 0,
        lruBytes: 0,
        evicted: 0
      };
    }

    async loadManifest(manifestUrl) {
      const gBridge = (typeof global.__esMinigameBridge !== 'undefined') ? global.__esMinigameBridge : null;
      const sdk = (typeof wx !== 'undefined' && wx) ? wx : ((typeof tt !== 'undefined' && tt) ? tt : null);
      if (sdk && gBridge && gBridge.lru && typeof gBridge.lru.fetch === 'function' && typeof sdk.getFileSystemManager === 'function') {
        const cacheKey = extractVersionedKey(manifestUrl, 'asset_index.json');
        const fullUrl = this.resolveUrl(manifestUrl);
        const localPath = await gBridge.lru.fetch(cacheKey, fullUrl, 0);
        if (typeof gBridge.lru.prunePrefix === 'function') {
          gBridge.lru.prunePrefix('asset_index.json', cacheKey);
        }
        const fsm = sdk.getFileSystemManager();
        const raw = (typeof fsm.readFile === 'function')
          ? await new Promise((resolve, reject) => {
            fsm.readFile({
              filePath: localPath,
              encoding: 'utf8',
              success: (res) => resolve(res.data),
              fail: reject
            });
          })
          : fsm.readFileSync(localPath, 'utf8');
        this.manifest = typeof raw === 'string' ? JSON.parse(raw) : JSON.parse(String.fromCharCode.apply(null, new Uint8Array(raw)));
        return this.manifest;
      }
      const resp = await fetch(manifestUrl);
      if (!resp.ok) throw new Error('Failed to fetch asset manifest: ' + resp.status);
      this.manifest = await resp.json();
      return this.manifest;
    }

    collectStarterPrefetchPlan(manifest, maxBytes) {
      const m = manifest || this.manifest;
      if (!m) return { targets: [], totalBytes: 0, skipped: 0 };
      const budget = (typeof maxBytes === 'number' && maxBytes > 0) ? maxBytes : DEFAULT_PREFETCH_MAX_BYTES;
      const sprites = m.sprites || {};
      const sounds = m.sounds || {};
      const seen = new Set();
      const targets = [];
      let totalBytes = 0;
      let skipped = 0;

      const pushItem = (kind, name, relUrl, size, priority) => {
        if (!relUrl || seen.has(relUrl)) return;
        const est = (typeof size === 'number' && size > 0) ? size : 0;
        if (totalBytes + est > budget) {
          skipped += 1;
          return;
        }
        seen.add(relUrl);
        totalBytes += est;
        targets.push({
          kind,
          name,
          key: relUrl,
          fullUrl: this.resolveUrl(relUrl),
          size: est,
          priority,
        });
      };

      const pushSprite = (name, priority) => {
        const entry = sprites[name];
        if (!entry || !Array.isArray(entry.frames)) return;
        for (let i = 0; i < entry.frames.length; i++) {
          const f = entry.frames[i];
          if (!f || !f.url) continue;
          if (f.rel && f.rel.indexOf('@2x') !== -1) continue;
          pushItem('sprite', name, f.url, f.size || 0, priority);
        }
      };

      for (let i = 0; i < STARTER_P0_SPRITES.length; i++) pushSprite(STARTER_P0_SPRITES[i], 0);
      for (let i = 0; i < STARTER_P1_SPRITES.length; i++) pushSprite(STARTER_P1_SPRITES[i], 1);
      for (let i = 0; i < STARTER_P2_SOUNDS.length; i++) {
        const sName = STARTER_P2_SOUNDS[i];
        if (sounds[sName]) pushItem('sound', sName, sounds[sName], 24576, 2);
      }
      for (let i = 0; i < STARTER_P3_SPRITES.length; i++) pushSprite(STARTER_P3_SPRITES[i], 3);

      return { targets, totalBytes, skipped };
    }

    touchLru(relPath, url, size) {
      if (this.lruIndex.has(relPath)) {
        this.totalCachedBytes -= this.lruIndex.get(relPath).size;
        this.lruIndex.delete(relPath);
      }
      this.lruIndex.set(relPath, { url, size, lastAccess: Date.now() });
      this.totalCachedBytes += size;
      const evicted = this.evictIfNeeded();
      this.stats.lruBytes = this.totalCachedBytes;
      this.stats.evicted += evicted.length;
    }

    evictIfNeeded() {
      if (this.totalCachedBytes <= this.maxCacheBytes) return [];
      const evicted = [];
      for (const [path, meta] of this.lruIndex.entries()) {
        if (this.totalCachedBytes <= this.maxCacheBytes) break;
        this.lruIndex.delete(path);
        this.totalCachedBytes -= meta.size;
        evicted.push(path);
      }
      return evicted;
    }

    resolveUrl(cdnUrl) {
      if (/^https?:\/\//i.test(cdnUrl)) return cdnUrl;
      const encoded = cdnUrl
        .replace(/^\/+/, '')
        .split('/')
        .map((seg) => encodeURIComponent(seg))
        .join('/');
      return this.baseUrl ? this.baseUrl + '/' + encoded : encoded;
    }

    notifyEngine(relPath, ok) {
      if (typeof global.Module !== 'undefined' && typeof global.Module.ccall === 'function') {
        try {
          global.Module.ccall('esOnCdnAssetReady', null, ['string', 'number'], [relPath, ok ? 1 : 0]);
        } catch (err) {
          console.error('[cdn] esOnCdnAssetReady error for', relPath, err);
        }
      }
    }

    onMemfsUnlinked(relPath) {
      const normRel = relPath.startsWith('/') ? relPath : '/' + relPath;
      this.completed.delete(normRel);
    }

    enqueue(relPath, cdnUrl, priority = 0) {
      const normRel = relPath.startsWith('/') ? relPath : '/' + relPath;
      if (this.completed.has(normRel)) {
        let existsInMemfs = true;
        try {
          if (typeof global.Module !== 'undefined' && global.Module.FS && typeof global.Module.FS.analyzePath === 'function') {
            existsInMemfs = Boolean(global.Module.FS.analyzePath(normRel).exists);
          }
        } catch (_) {
          existsInMemfs = false;
        }
        if (existsInMemfs) {
          this.notifyEngine(normRel, true);
          return;
        }
        // MEMFS copy was unlinked after GPU upload/eviction; re-fetch from disk LRU / HTTP cache.
        this.completed.delete(normRel);
      }
      if (this.inFlight.has(normRel)) {
        this.stats.deduped += 1;
        return;
      }

      // Fast path: if already in minigame disk LRU cache, read into MEMFS via microtask
      // without occupying any network concurrency slot.
      const gBridge = (typeof global.__esMinigameBridge !== 'undefined') ? global.__esMinigameBridge : null;
      const sdk = (typeof wx !== 'undefined' && wx) ? wx : ((typeof tt !== 'undefined' && tt) ? tt : null);
      if (sdk && gBridge && gBridge.lru && typeof gBridge.lru.get === 'function' && typeof sdk.getFileSystemManager === 'function') {
        const key = cdnUrl || normRel;
        const cachedPath = gBridge.lru.get(key);
        if (cachedPath) {
          this.inFlight.add(normRel);
          this.stats.requests += 1;
          this._updateQueueStats();
          const fsm = sdk.getFileSystemManager();
          const finishRead = (raw) => {
            let ok = false;
            try {
              const bytes = raw instanceof Uint8Array ? raw : new Uint8Array(raw);
              if (typeof global.Module !== 'undefined' && global.Module.FS) {
                mkdirp(global.Module.FS, normRel);
                global.Module.FS.writeFile(normRel, bytes);
              }
              this.stats.bytes += bytes.byteLength;
              this.stats.completed += 1;
              this.touchLru(normRel, cdnUrl, bytes.byteLength);
              this.completed.add(normRel);
              ok = true;
            } catch (err) {
              console.warn('[cdn] disk cache write to MEMFS failed for', normRel, err);
              this.stats.failed += 1;
            }
            this.inFlight.delete(normRel);
            this._updateQueueStats();
            this.notifyEngine(normRel, ok);
          };
          if (typeof fsm.readFile === 'function') {
            fsm.readFile({
              filePath: cachedPath,
              success: (res) => finishRead(res.data),
              fail: (err) => {
                console.warn('[cdn] async disk cache read failed for', normRel, err);
                if (typeof gBridge.lru.remove === 'function') gBridge.lru.remove(key);
                this.stats.failed += 1;
                this.inFlight.delete(normRel);
                this._updateQueueStats();
                this.notifyEngine(normRel, false);
              }
            });
          } else {
            Promise.resolve().then(() => {
              try {
                finishRead(fsm.readFileSync(cachedPath));
              } catch (err) {
                console.warn('[cdn] disk cache read failed for', normRel, err);
                if (typeof gBridge.lru.remove === 'function') gBridge.lru.remove(key);
                this.stats.failed += 1;
                this.inFlight.delete(normRel);
                this._updateQueueStats();
                this.notifyEngine(normRel, false);
              }
            });
          }
          return;
        }
      }
      // Check if already in queue; promote L1 -> L0 if needed.
      const idxL0 = this.queueL0.findIndex((it) => it.relPath === normRel);
      if (idxL0 >= 0) {
        this.stats.deduped += 1;
        return;
      }
      const idxL1 = this.queueL1.findIndex((it) => it.relPath === normRel);
      if (idxL1 >= 0) {
        if (priority === 0) {
          const item = this.queueL1.splice(idxL1, 1)[0];
          item.priority = 0;
          this.queueL0.push(item);
        } else {
          this.stats.deduped += 1;
        }
        this._updateQueueStats();
        this._pump();
        return;
      }

      const task = { relPath: normRel, cdnUrl, priority: priority === 0 ? 0 : 1, retries: RETRY_DELAYS_MS.length, attempt: 0 };
      if (task.priority === 0) this.queueL0.push(task);
      else this.queueL1.push(task);
      this.stats.requests += 1;
      this._updateQueueStats();
      this._pump();
    }

    _updateQueueStats() {
      this.stats.inFlight = this.activeL0 + this.activeL1;
      this.stats.queuedL0 = this.queueL0.length;
      this.stats.queuedL1 = this.queueL1.length;
      this.stats.mb = Number((this.stats.bytes / (1024 * 1024)).toFixed(3));
    }

    _pump() {
      while (this.queueL0.length > 0 && (this.activeL0 + this.activeL1) < MAX_CONCURRENT_L0) {
        const task = this.queueL0.shift();
        this._runTask(task, 0);
      }
      while (
        this.queueL1.length > 0 &&
        this.activeL1 < MAX_CONCURRENT_L1 &&
        (this.activeL0 + this.activeL1) < MAX_CONCURRENT_L0
      ) {
        const task = this.queueL1.shift();
        this._runTask(task, 1);
      }
      this._updateQueueStats();
    }

    async _runTask(task, lane) {
      this.inFlight.add(task.relPath);
      if (lane === 0) this.activeL0 += 1;
      else this.activeL1 += 1;
      this._updateQueueStats();

      const fullUrl = this.resolveUrl(task.cdnUrl);
      let ok = false;
      try {
        const gBridge = (typeof global.__esMinigameBridge !== 'undefined') ? global.__esMinigameBridge : null;
        const sdk = (typeof wx !== 'undefined' && wx) ? wx : ((typeof tt !== 'undefined' && tt) ? tt : null);
        let bytes = null;

        if (sdk && gBridge && gBridge.lru && typeof gBridge.lru.fetch === 'function' && typeof sdk.getFileSystemManager === 'function') {
          // Minigame sandbox (no fetch API): disk-backed USER_DATA_PATH LRU cache (async readFile).
          const key = task.cdnUrl || task.relPath;
          const localPath = await gBridge.lru.fetch(key, fullUrl);
          const fsm = sdk.getFileSystemManager();
          const raw = (typeof fsm.readFile === 'function')
            ? await new Promise((resolve, reject) => {
              fsm.readFile({
                filePath: localPath,
                success: (res) => resolve(res.data),
                fail: (err) => {
                  if (typeof gBridge.lru.remove === 'function') gBridge.lru.remove(key);
                  reject(err);
                }
              });
            })
            : fsm.readFileSync(localPath);
          bytes = raw instanceof Uint8Array ? raw : new Uint8Array(raw);
        } else {
          // Web browser: fetch with 15s AbortController timeout.
          const controller = (typeof AbortController !== 'undefined') ? new AbortController() : null;
          const timer = controller ? setTimeout(() => controller.abort(), 15000) : null;
          try {
            const resp = await fetch(fullUrl, controller ? { signal: controller.signal } : undefined);
            if (!resp.ok) throw new Error('HTTP ' + resp.status);
            const buf = await resp.arrayBuffer();
            bytes = new Uint8Array(buf);
          } finally {
            if (timer !== null) clearTimeout(timer);
          }
        }

        if (typeof global.Module !== 'undefined' && global.Module.FS) {
          mkdirp(global.Module.FS, task.relPath);
          global.Module.FS.writeFile(task.relPath, bytes);
        }

        this.stats.bytes += bytes.byteLength;
        this.stats.completed += 1;
        this.touchLru(task.relPath, task.cdnUrl, bytes.byteLength);
        this.completed.add(task.relPath);
        ok = true;
      } catch (err) {
        if (task.retries > 0) {
          const delay = RETRY_DELAYS_MS[task.attempt] || 1200;
          task.attempt += 1;
          task.retries -= 1;
          this.inFlight.delete(task.relPath);
          if (lane === 0) this.activeL0 -= 1;
          else this.activeL1 -= 1;
          this._updateQueueStats();
          this._pump();
          setTimeout(() => {
            if (this.completed.has(task.relPath) || this.inFlight.has(task.relPath)) return;
            if (lane === 0) this.queueL0.push(task);
            else this.queueL1.push(task);
            this._updateQueueStats();
            this._pump();
          }, delay);
          return;
        }
        this.stats.failed += 1;
        console.warn('[cdn] failed to fetch', fullUrl, err);
      }

      this.inFlight.delete(task.relPath);
      if (lane === 0) this.activeL0 -= 1;
      else this.activeL1 -= 1;
      this._updateQueueStats();
      this.notifyEngine(task.relPath, ok);
      this._pump();
    }
  }

  global.CdnAssetLoader = CdnAssetLoader;

  // Default singleton wired to window.__esFetchCdnAsset and window.__esCdnStats
  const baseUrl = (typeof global.__ES_CDN_BASE_URL === 'string') ? global.__ES_CDN_BASE_URL : '';
  const defaultLoader = new CdnAssetLoader({ baseUrl });
  global.__esCdnLoader = defaultLoader;
  global.__esCdnStats = defaultLoader.stats;
  global.__esFetchCdnAsset = function (relPath, cdnUrl, priority) {
    defaultLoader.enqueue(relPath, cdnUrl, typeof priority === 'number' ? priority : 0);
  };
})(typeof globalThis !== 'undefined' ? globalThis : (typeof GameGlobal !== 'undefined' ? GameGlobal : window));
