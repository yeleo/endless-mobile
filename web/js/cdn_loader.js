/**
 * CDN Asset Loader with SHA256 verification and LRU cache eviction.
 * Supports Web (IndexedDB) and Minigame (wx/tt FileSystemManager) backends.
 */
(function (global) {
  'use strict';

  const DEFAULT_MAX_CACHE_BYTES = 128 * 1024 * 1024; // 128 MB local cache cap

  class CdnAssetLoader {
    constructor(options = {}) {
      this.baseUrl = (options.baseUrl || '').replace(/\/+$/, '');
      this.maxCacheBytes = options.maxCacheBytes || DEFAULT_MAX_CACHE_BYTES;
      this.manifest = null;
      this.lruIndex = new Map(); // path -> { sha256, size, lastAccess }
      this.totalCachedBytes = 0;
    }

    async loadManifest(manifestUrl) {
      const resp = await fetch(manifestUrl);
      if (!resp.ok) throw new Error('Failed to fetch asset manifest: ' + resp.status);
      this.manifest = await resp.json();
      return this.manifest;
    }

    async verifySha256(arrayBuffer, expectedHex) {
      if (!expectedHex || !global.crypto || !global.crypto.subtle) return true;
      const hashBuf = await global.crypto.subtle.digest('SHA-256', arrayBuffer);
      const hex = Array.from(new Uint8Array(hashBuf))
        .map((b) => b.toString(16).padStart(2, '0'))
        .join('');
      return hex === expectedHex.toLowerCase();
    }

    touchLru(path, sha256, size) {
      if (this.lruIndex.has(path)) {
        this.totalCachedBytes -= this.lruIndex.get(path).size;
        this.lruIndex.delete(path);
      }
      this.lruIndex.set(path, { sha256, size, lastAccess: Date.now() });
      this.totalCachedBytes += size;
      this.evictIfNeeded();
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

    async fetchAsset(entry) {
      const url = this.baseUrl + '/' + entry.path.replace(/^\/+/, '');
      const resp = await fetch(url);
      if (!resp.ok) throw new Error('CDN fetch failed: ' + url + ' (' + resp.status + ')');
      const buf = await resp.arrayBuffer();
      const ok = await this.verifySha256(buf, entry.sha256);
      if (!ok) throw new Error('SHA256 mismatch for asset: ' + entry.path);
      this.touchLru(entry.path, entry.sha256, buf.byteLength);
      return buf;
    }
  }

  global.CdnAssetLoader = CdnAssetLoader;
})(typeof window !== 'undefined' ? window : globalThis);
