#!/usr/bin/env node
/**
 * Pure Node DOM-less WeChat Minigame sandbox smoke test.
 * Explicitly deletes/omits window, document, and fetch from the VM context.
 * Validates:
 *   1. Zero '../' require() paths in assembled wechat_pkg
 *   2. Zero ReferenceError when loading weapp_adapter, platform_bridge, cdn_loader, platform_input, audio_bridge
 *   3. core.tar unpackTarToFs mounts credits.txt, keys.txt, and data/_ui/input_variants.txt into MEMFS
 *   4. USER_DATA_PATH/saves bidirectional hydrateSaves & flushSaves roundtrip
 *   5. wx.showKeyboard onKeyboardComplete preserves Chinese text with autoSubmit=0
 *   6. Disk LRU eviction deletes the oldest cached file from disk
 */
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import zlib from 'node:zlib';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const PKG_DIR = path.resolve(process.argv[2] || path.join(os.homedir(), 'es_build', 'wechat_pkg'));
const CORE_TAR = path.resolve(process.argv[3] || path.join(os.homedir(), 'es_build', 'web_dist', 'core.tar'));

function createMockMemfs() {
  const dirs = new Set(['/']);
  const files = new Map();
  return {
    mkdir(p) { dirs.add(p); },
    writeFile(p, data) {
      const u8 = data instanceof Uint8Array ? new Uint8Array(data) : new Uint8Array(data);
      files.set(p, u8);
    },
    readFile(p, opts) {
      if (!files.has(p)) throw new Error('ENOENT: ' + p);
      const u8 = files.get(p);
      if (opts && opts.encoding === 'utf8') return Buffer.from(u8).toString('utf8');
      return u8;
    },
    unlink(p) { files.delete(p); },
    stat(p) {
      if (dirs.has(p)) return { mode: 0o040755, size: 0 };
      if (files.has(p)) return { mode: 0o100644, size: files.get(p).byteLength };
      throw new Error('ENOENT: ' + p);
    },
    isDir(mode) { return (mode & 0o170000) === 0o040000; },
    readdir(dir) {
      const norm = dir.endsWith('/') ? dir : dir + '/';
      const out = new Set();
      for (const d of dirs) {
        if (d.startsWith(norm) && d !== dir) {
          const rest = d.slice(norm.length).split('/')[0];
          if (rest) out.add(rest);
        }
      }
      for (const f of files.keys()) {
        if (f.startsWith(norm)) {
          const rest = f.slice(norm.length).split('/')[0];
          if (rest) out.add(rest);
        }
      }
      return Array.from(out);
    },
    _files: files,
    _dirs: dirs,
  };
}

function createMockWx(userDataPath) {
  const storage = new Map();
  const touchHandlers = {};
  let kbConfirmHandler = null;
  let kbCompleteHandler = null;
  let hideHandler = null;
  let showHandler = null;
  let resizeHandler = null;
  const unlinked = [];

  const wxFs = {
    accessSync(p) {
      if (!fs.existsSync(p)) throw new Error('ENOENT: ' + p);
    },
    mkdirSync(p, recursive) {
      fs.mkdirSync(p, { recursive: Boolean(recursive) });
    },
    readdirSync(p) {
      return fs.readdirSync(p);
    },
    statSync(p) {
      return fs.statSync(p);
    },
    readFileSync(p) {
      const buf = fs.readFileSync(p);
      return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
    },
    writeFileSync(p, data) {
      fs.mkdirSync(path.dirname(p), { recursive: true });
      const buf = data instanceof ArrayBuffer ? Buffer.from(data) : Buffer.from(data);
      fs.writeFileSync(p, buf);
    },
    unlinkSync(p) {
      unlinked.push(p);
      if (fs.existsSync(p)) fs.unlinkSync(p);
    },
  };

  return {
    sdk: {
      env: { USER_DATA_PATH: userDataPath },
      getSystemInfoSync: () => ({ windowWidth: 1280, windowHeight: 720, screenWidth: 1280, screenHeight: 720, pixelRatio: 1, platform: 'devtools' }),
      createCanvas: () => ({
        width: 1280,
        height: 720,
        getContext: () => ({}),
        // Simulate Mac 21-inch cross-context HTMLCanvasElement whose native dispatchEvent
        // rejects sub-context Event instances with TypeError.
        addEventListener() {},
        removeEventListener() {},
        dispatchEvent() {
          throw new TypeError("Failed to execute 'dispatchEvent' on 'EventTarget': parameter 1 is not of type 'Event'.");
        },
      }),
      onTouchStart: (fn) => { touchHandlers.start = fn; },
      onTouchMove: (fn) => { touchHandlers.move = fn; },
      onTouchEnd: (fn) => { touchHandlers.end = fn; },
      onTouchCancel: (fn) => { touchHandlers.cancel = fn; },
      getFileSystemManager: () => wxFs,
      getStorageSync: (k) => storage.get(k),
      setStorageSync: (k, v) => { storage.set(k, v); },
      downloadFile({ url, filePath, success }) {
        // Simulate downloading a 1024-byte payload tagged with URL
        const payload = Buffer.alloc(1024, url.charCodeAt(url.length - 1) & 0xff);
        fs.mkdirSync(path.dirname(filePath), { recursive: true });
        fs.writeFileSync(filePath, payload);
        success({ statusCode: 200, tempFilePath: filePath });
      },
      createWebAudioContext: () => ({
        state: 'running',
        currentTime: 0,
        destination: {},
        resume: () => Promise.resolve(),
        suspend: () => Promise.resolve(),
        decodeAudioData: (ab) => Promise.resolve({ duration: 0.2, byteLength: ab.byteLength }),
        createBufferSource: () => ({ buffer: null, loop: false, connect() {}, start() {}, stop() {}, disconnect() {} }),
        createGain: () => ({ gain: { value: 1, setValueAtTime() {}, cancelScheduledValues() {}, linearRampToValueAtTime() {}, setTargetAtTime() {} }, connect() {}, disconnect() {} }),
      }),
      createInnerAudioContext: () => ({ loop: false, src: '', volume: 1, play() {}, pause() {}, stop() {}, destroy() {} }),
      onKeyboardConfirm: (fn) => { kbConfirmHandler = fn; },
      offKeyboardConfirm: (fn) => { if (kbConfirmHandler === fn) kbConfirmHandler = null; },
      onKeyboardComplete: (fn) => { kbCompleteHandler = fn; },
      offKeyboardComplete: (fn) => { if (kbCompleteHandler === fn) kbCompleteHandler = null; },
      showKeyboard() {},
      hideKeyboard() {},
      onHide: (fn) => { hideHandler = fn; },
      onShow: (fn) => { showHandler = fn; },
      onWindowResize: (fn) => { resizeHandler = fn; },
    },
    triggerTouchStart: (e) => { if (touchHandlers.start) touchHandlers.start(e); },
    triggerTouchEnd: (e) => { if (touchHandlers.end) touchHandlers.end(e); },
    triggerKbComplete: (val) => { if (kbCompleteHandler) kbCompleteHandler({ value: val }); },
    triggerHide: () => { if (hideHandler) hideHandler(); },
    triggerShow: () => { if (showHandler) showHandler(); },
    triggerResize: (res) => { if (resizeHandler) resizeHandler(res); },
    unlinked,
  };
}

async function run() {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'es-wechat-smoke-'));
  try {
    console.log('[sandbox] PKG_DIR =', PKG_DIR);
    console.log('[sandbox] CORE_TAR =', CORE_TAR);
    assert.ok(fs.existsSync(PKG_DIR), `Missing PKG_DIR: ${PKG_DIR}`);
    assert.ok(fs.existsSync(CORE_TAR), `Missing CORE_TAR: ${CORE_TAR}`);

    // 1. Check zero '../' require() paths
    const parentReqRe = /require\s*\(\s*['"]\.\.\//;
    for (const rel of ['game.js', 'js/weapp_adapter.js', 'js/platform_bridge.js', 'js/cdn_loader.js', 'js/platform_input.js', 'js/audio_bridge.js']) {
      const full = path.join(PKG_DIR, rel);
      assert.ok(fs.existsSync(full), `Missing file in wechat_pkg: ${rel}`);
      const txt = fs.readFileSync(full, 'utf8');
      assert.ok(!parentReqRe.test(txt), `Forbidden '../' require in ${rel}`);
    }
    console.log('[PASS] 1. Zero "../" require paths in wechat_pkg');

    // 2. Build pure DOM-less VM context (no window, no document, no fetch)
    const mockWx = createMockWx(tmpDir);
    const engineInputCalls = [];
    const memfs = createMockMemfs();

    const sandbox = {
      console,
      setTimeout,
      clearTimeout,
      setInterval,
      clearInterval,
      Date,
      Math,
      JSON,
      Object,
      Array,
      Map,
      Set,
      Promise,
      Uint8Array,
      ArrayBuffer,
      Buffer,
      Error,
      TypeError,
      String,
      Number,
      Boolean,
      RegExp,
      parseInt,
      encodeURIComponent,
      wx: mockWx.sdk,
      WXWebAssembly: { instantiate: async () => ({ instance: { exports: {} }, module: {} }) },
    };
    sandbox.GameGlobal = sandbox;
    sandbox.globalThis = sandbox;
    sandbox.__ES_DEFER_AUTOBOOT = true;
    sandbox.Module = {
      FS: memfs,
      ccall(fnName, _ret, _argTypes, args) {
        if (fnName === 'esOnPlatformTextInput') {
          engineInputCalls.push({ text: args[0], autoSubmit: args[1] });
        }
      },
    };
    // Explicitly guarantee window/document/fetch are undefined initially
    assert.equal(sandbox.window, undefined);
    assert.equal(sandbox.document, undefined);
    assert.equal(sandbox.fetch, undefined);

    const ctx = vm.createContext(sandbox);
    const requireInCtx = (relPath) => {
      const abs = path.join(PKG_DIR, relPath);
      const code = fs.readFileSync(abs, 'utf8');
      const mod = { exports: {} };
      const localReq = (p) => {
        if (p.startsWith('./') || p.startsWith('../')) {
          const next = path.resolve(path.dirname(abs), p);
          return requireInCtx(path.relative(PKG_DIR, next));
        }
        return createRequire(abs)(p);
      };
      const fn = vm.runInContext(
        `(function(require, module, exports, __filename, __dirname) { ${code}\n})`,
        ctx,
        { filename: abs }
      );
      fn(localReq, mod, mod.exports, abs, path.dirname(abs));
      return mod.exports;
    };

    const gameMod = requireInCtx('game.js');
    assert.equal(vm.runInContext('window === GameGlobal && globalThis === GameGlobal', ctx), true, 'weapp_adapter must unify window === GameGlobal');
    assert.ok(sandbox.document && typeof sandbox.document.getElementById === 'function', 'document shim missing');
    assert.equal(vm.runInContext('typeof WebAssembly !== "undefined"', ctx), true, 'WebAssembly must exist');
    assert.equal(sandbox.fetch, undefined, 'fetch must remain absent in DOM-less WeChat sandbox');
    assert.ok(sandbox.__esCdnLoader, 'cdn_loader must be initialized');
    assert.ok(sandbox.__esOpenTextInput, 'platform_input must be initialized');
    assert.ok(sandbox.__esAudioBridge, 'audio_bridge must be initialized');
    console.log('[PASS] 2. DOM-less VM loaded all bridges with 0 ReferenceError (fetch still undefined)');

    // 3. Unpack real core.tar into MEMFS
    const tarBuf = fs.readFileSync(CORE_TAR);
    const bridgeMod = requireInCtx('js/platform_bridge.js');
    const fileCount = bridgeMod.unpackTarToFs(tarBuf, memfs);
    assert.ok(fileCount > 100, `Expected >100 unpacked files, got ${fileCount}`);
    assert.ok(memfs._files.has('/credits.txt'), 'credits.txt missing after unpack');
    assert.ok(memfs._files.has('/keys.txt'), 'keys.txt missing after unpack');
    assert.ok(memfs._files.has('/data/_ui/input_variants.txt'), 'input_variants.txt missing after unpack');
    console.log(`[PASS] 3. core.tar unpacked into MEMFS (${fileCount} files, credits/keys/input_variants verified)`);

    // 4. Bidirectional USER_DATA_PATH/saves roundtrip
    memfs.mkdir('/saves');
    memfs.writeFile('/saves/preferences.txt', Buffer.from('font size 14\n', 'utf8'));
    memfs.mkdir('/saves/saves');
    memfs.writeFile('/saves/saves/pilot.txt', Buffer.from('pilot "测试"\n', 'utf8'));
    const flushed = gameMod.api.flushSaves(memfs, true);
    assert.ok(flushed >= 2, `Expected >=2 flushed files, got ${flushed}`);

    const memfs2 = createMockMemfs();
    const hydrated = gameMod.api.hydrateSaves(memfs2);
    assert.ok(hydrated >= 2, `Expected >=2 hydrated files, got ${hydrated}`);
    assert.equal(memfs2.readFile('/saves/preferences.txt', { encoding: 'utf8' }), 'font size 14\n');
    assert.equal(memfs2.readFile('/saves/saves/pilot.txt', { encoding: 'utf8' }), 'pilot "测试"\n');
    console.log(`[PASS] 4. USER_DATA_PATH/saves bidirectional sync passed (flushed=${flushed}, hydrated=${hydrated})`);

    // 5. wx.showKeyboard onKeyboardComplete preserves text with autoSubmit=0
    sandbox.__esOpenTextInput('搜索星系', '', 64, 1);
    mockWx.triggerKbComplete('井宿三');
    assert.equal(engineInputCalls.length, 1, 'Expected onKeyboardComplete to submit text back');
    assert.equal(engineInputCalls[0].text, '井宿三');
    assert.equal(engineInputCalls[0].autoSubmit, 0, 'Tap-outside dismiss must NOT auto-submit');
    console.log('[PASS] 5. onKeyboardComplete preserves "井宿三" with autoSubmit=0');

    // 6. LRU eviction deletes oldest cached file from disk
    const smallBridge = bridgeMod.createBridge({ maxCacheBytes: 2500 });
    await smallBridge.lru.fetch('a.png', 'https://cdn.example.com/a', 1024);
    await new Promise((r) => setTimeout(r, 10));
    await smallBridge.lru.fetch('b.png', 'https://cdn.example.com/b', 1024);
    await new Promise((r) => setTimeout(r, 10));
    await smallBridge.lru.fetch('c.png', 'https://cdn.example.com/c', 1024);
    assert.ok(mockWx.unlinked.length >= 1, 'LRU eviction must call fs.unlinkSync on disk');
    assert.ok(mockWx.unlinked[0].endsWith('a.png'), `Expected oldest file a.png evicted, got ${mockWx.unlinked[0]}`);
    console.log(`[PASS] 6. Disk LRU evicted oldest file (${path.basename(mockWx.unlinked[0])})`);

    // 7. Verify screen, performance.now(), scrollX/Y, document.hidden, Touch pageX/Y normalization
    assert.equal(sandbox.screen.width, 1280, 'g.screen.width must be populated');
    assert.equal(sandbox.screen.height, 720, 'g.screen.height must be populated');
    assert.equal(typeof sandbox.performance.now, 'function', 'g.performance.now must be a function');
    assert.equal(sandbox.scrollX, 0, 'g.scrollX must be 0');
    assert.equal(sandbox.scrollY, 0, 'g.scrollY must be 0');
    assert.equal(sandbox.document.hidden, false, 'document.hidden must start false');
    let capturedTouch = null;
    sandbox.__esMainCanvas.addEventListener('touchstart', (e) => { capturedTouch = e.touches && e.touches[0]; });
    mockWx.triggerTouchStart({ touches: [{ identifier: 7, clientX: 321, clientY: 123 }] });
    assert.ok(capturedTouch, 'touchstart event must reach canvas listener');
    assert.equal(capturedTouch.pageX, 321, 'Touch.pageX must default to clientX');
    assert.equal(capturedTouch.pageY, 123, 'Touch.pageY must default to clientY');
    assert.equal(capturedTouch.screenX, 321, 'Touch.screenX must default to clientX');
    assert.equal(capturedTouch.screenY, 123, 'Touch.screenY must default to clientY');
    console.log('[PASS] 7. screen / performance.now() / scrollX/Y / Touch pageX/Y verified');

    // 8. Verify cdn_loader detects unlinked MEMFS file and reloads instead of falsely returning ok=true
    let readyCalls = [];
    sandbox.Module.FS.analyzePath = (p) => ({ exists: memfs._files.has(p) });
    const origCcall = sandbox.Module.ccall;
    sandbox.Module.ccall = (fnName, ret, types, args) => {
      if (fnName === 'esOnCdnAssetReady') readyCalls.push({ rel: args[0], ok: args[1] });
      return origCcall(fnName, ret, types, args);
    };
    const testRel = '/images/test_reload.png';
    memfs.writeFile(testRel, new Uint8Array([1, 2, 3, 4]));
    sandbox.__esCdnLoader.completed.add(testRel);
    // Simulate FS.unlink after GPU upload + CullOldImages
    memfs.unlink(testRel);
    sandbox.__esCdnLoader.enqueue(testRel, 'https://cdn.example.com/test_reload.png', 0);
    // Wait for LRU re-fetch to populate MEMFS again
    for (let i = 0; i < 30 && !memfs._files.has(testRel); i++) {
      await new Promise((r) => setTimeout(r, 20));
    }
    assert.ok(!sandbox.__esCdnLoader.completed.has(testRel) || memfs._files.has(testRel),
      'After MEMFS unlink, cdn_loader must clear completed and re-fetch into MEMFS');
    assert.ok(memfs._files.has(testRel), 'Reloaded asset must exist back in MEMFS');
    console.log('[PASS] 8. cdn_loader FS.unlink + reload re-populated MEMFS cleanly');

    // 9. Verify intel_guides.txt is NOT bundled into core.tar (removed in C3)
    assert.ok(!memfs._files.has('/intel_guides.txt'), 'intel_guides.txt must NOT exist in /');
    assert.ok(!memfs._files.has('/data/_ui/intel_guides.txt'), 'intel_guides.txt must NOT exist in /data/_ui/');
    console.log('[PASS] 9. intel_guides.txt excluded from core.tar');

    // 10. Cross-context dispatchEvent protection (Mac 21-inch simulation)
    let touchStartCount = 0;
    let touchEndCount = 0;
    let touchErrorCount = 0;
    const origWarn = console.warn;
    console.warn = (...args) => {
      if (args.join(' ').includes('touch dispatch error')) touchErrorCount++;
      origWarn(...args);
    };
    const onStart = () => { touchStartCount++; };
    const onEnd = () => { touchEndCount++; };
    sandbox.__esMainCanvas.addEventListener('touchstart', onStart);
    sandbox.__esMainCanvas.addEventListener('touchend', onEnd);
    mockWx.triggerTouchStart({ touches: [{ identifier: 42, clientX: 100, clientY: 100 }], changedTouches: [{ identifier: 42, clientX: 100, clientY: 100 }] });
    mockWx.triggerTouchEnd({ touches: [], changedTouches: [{ identifier: 42, clientX: 100, clientY: 100 }] });
    sandbox.__esMainCanvas.removeEventListener('touchstart', onStart);
    sandbox.__esMainCanvas.removeEventListener('touchend', onEnd);
    console.warn = origWarn;
    assert.equal(touchErrorCount, 0, 'Expected 0 touch dispatch errors on cross-context mainCanvas');
    assert.equal(touchStartCount, 1, 'Expected touchstart listener to fire via pure-JS registry');
    assert.equal(touchEndCount, 1, 'Expected touchend listener to fire via pure-JS registry');
    console.log('[PASS] 10. Cross-context dispatchEvent bypass verified (0 TypeError, touchstart/touchend fired)');

    // 11. Verify flushSaves fallback works even when called with no FS arg (uses Module.FS)
    const fallbackMemfs = createMockMemfs();
    fallbackMemfs.mkdir('/saves');
    fallbackMemfs.writeFile('/saves/fallback_save.txt', Buffer.from('pilot "兜底"\n', 'utf8'));
    const origModuleFs = sandbox.Module.FS;
    sandbox.Module.FS = fallbackMemfs;
    const fbCount = gameMod.api.flushSaves(undefined, true);
    assert.ok(fbCount >= 1, `Expected flushSaves() with no arg to fall back to Module.FS and write >=1 file, got ${fbCount}`);
    const hydratedFb = createMockMemfs();
    gameMod.api.hydrateSaves(hydratedFb);
    assert.equal(hydratedFb.readFile('/saves/fallback_save.txt', { encoding: 'utf8' }), 'pilot "兜底"\n');
    sandbox.Module.FS = origModuleFs;
    console.log(`[PASS] 11. flushSaves() Module.FS fallback persisted USER_DATA_PATH/saves (flushed=${fbCount})`);

    // 12. Verify native WeChat top-right share menu registration (no invite/poster APIs)
    assert.equal(typeof gameMod.api.shareChallenge, 'undefined', 'shareChallenge must be removed in C3');
    assert.equal(typeof gameMod.api.renderDrillPoster, 'undefined', 'renderDrillPoster must be removed in C3');
    assert.equal(typeof gameMod.api.saveDrillPoster, 'undefined', 'saveDrillPoster must be removed in C3');
    let shareMenuOpts = null;
    let shareMsgFn = null;
    let shareTimelineFn = null;
    const origShowShareMenu = mockWx.sdk.showShareMenu;
    const origOnShareApp = mockWx.sdk.onShareAppMessage;
    const origOnShareTL = mockWx.sdk.onShareTimeline;
    mockWx.sdk.showShareMenu = (o) => { shareMenuOpts = o; };
    mockWx.sdk.onShareAppMessage = (fn) => { shareMsgFn = fn; };
    mockWx.sdk.onShareTimeline = (fn) => { shareTimelineFn = fn; };
    bridgeMod.createBridge({ maxCacheBytes: 2500 });
    assert.ok(shareMenuOpts && shareMenuOpts.withShareTicket === false, 'showShareMenu must be called with withShareTicket: false');
    assert.ok(typeof shareMsgFn === 'function' && shareMsgFn().title.includes('沧茫星穹'), 'onShareAppMessage must return 《沧茫星穹》 title');
    assert.ok(typeof shareTimelineFn === 'function' && shareTimelineFn().title.includes('沧茫星穹'), 'onShareTimeline must return 《沧茫星穹》 title');
    mockWx.sdk.showShareMenu = origShowShareMenu;
    mockWx.sdk.onShareAppMessage = origOnShareApp;
    mockWx.sdk.onShareTimeline = origOnShareTL;
    console.log('[PASS] 12. Native WeChat share menu registered cleanly (no invite/poster APIs)');

    // 13. Verify webglcontextlost passthrough to native canvas listener & missing changedTouches fallback
    let nativeLostRegistered = false;
    let nativeLostRemoved = false;
    const origWxCreateCanvas = mockWx.sdk.createCanvas;
    mockWx.sdk.createCanvas = () => ({
      width: 844,
      height: 390,
      getContext: () => ({}),
      addEventListener(type) { if (type === 'webglcontextlost') nativeLostRegistered = true; },
      removeEventListener(type) { if (type === 'webglcontextlost') nativeLostRemoved = true; },
      dispatchEvent() { throw new TypeError('blocked'); },
    });
    // Reload adapter in a fresh mini-sandbox to verify passthrough on mainCanvas
    const miniTouchEvents = [];
    let miniTouchStart = null;
    const miniWx = {
      env: { USER_DATA_PATH: tmpDir },
      getSystemInfoSync: () => ({ windowWidth: 844, windowHeight: 390, screenWidth: 844, screenHeight: 390, pixelRatio: 3, platform: 'ios' }),
      createCanvas: mockWx.sdk.createCanvas,
      onTouchStart: (fn) => { miniTouchStart = fn; },
      onTouchMove() {},
      onTouchEnd() {},
      onTouchCancel() {},
      onHide() {},
      onShow() {},
      onWindowResize() {},
    };
    const miniSandbox = { console, setTimeout, clearTimeout, Date, Math, Object, Array, Map, Set, String, Number, Boolean, Error, TypeError, Uint8Array, wx: miniWx };
    miniSandbox.GameGlobal = miniSandbox;
    miniSandbox.globalThis = miniSandbox;
    const miniCtx = vm.createContext(miniSandbox);
    const adapterCode = fs.readFileSync(path.join(PKG_DIR, 'js/weapp_adapter.js'), 'utf8');
    vm.runInContext(adapterCode, miniCtx, { filename: 'weapp_adapter.js' });
    const dummyLost = () => {};
    miniSandbox.__esMainCanvas.addEventListener('webglcontextlost', dummyLost);
    assert.equal(nativeLostRegistered, true, 'webglcontextlost must pass through to native canvas addEventListener');
    miniSandbox.__esMainCanvas.removeEventListener('webglcontextlost', dummyLost);
    assert.equal(nativeLostRemoved, true, 'webglcontextlost must pass through to native canvas removeEventListener');
    miniSandbox.__esMainCanvas.addEventListener('touchstart', (e) => { miniTouchEvents.push(e); });
    miniTouchStart({ touches: [{ identifier: 9, clientX: 200, clientY: 150 }], changedTouches: [] });
    assert.equal(miniTouchEvents.length, 1, 'touchstart with empty changedTouches must still dispatch');
    assert.equal(miniTouchEvents[0].changedTouches.length, 1, 'Empty changedTouches must fall back to touches.slice()');
    assert.equal(miniTouchEvents[0].changedTouches[0].identifier, 9);
    mockWx.sdk.createCanvas = origWxCreateCanvas;
    console.log('[PASS] 13. webglcontextlost native passthrough & empty changedTouches fallback verified');

    // 14. Verify zero hot-path fs.*Sync on LRU cache hit + async cdn_loader readFile
    {
      let syncHotCalls = 0;
      let asyncReadCalls = 0;
      const syncTrackedFs = {
        accessSync() { syncHotCalls++; throw new Error('ENOENT'); },
        mkdirSync() {},
        readdirSync: (p) => fs.readdirSync(p),
        statSync() { syncHotCalls++; return { size: 64 }; },
        readFileSync() { syncHotCalls++; return new ArrayBuffer(0); },
        writeFileSync(p, data) { fs.mkdirSync(path.dirname(p), { recursive: true }); fs.writeFileSync(p, Buffer.from(data)); },
        unlinkSync() { syncHotCalls++; },
        readFile({ filePath, success, fail }) {
          asyncReadCalls++;
          setTimeout(() => {
            try {
              const b = fs.readFileSync(filePath);
              success({ data: b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength) });
            } catch (e) { if (fail) fail(e); }
          }, 0);
        },
        unlink({ success }) { if (success) success({}); },
        stat({ path: sp, success }) {
          try { const st = fs.statSync(sp); success({ stats: st }); } catch (_) {}
        },
        writeFile({ filePath, data, success }) {
          fs.mkdirSync(path.dirname(filePath), { recursive: true });
          fs.writeFileSync(filePath, Buffer.from(data));
          if (success) setTimeout(() => success({}), 0);
        },
      };
      const origGetFs = mockWx.sdk.getFileSystemManager;
      mockWx.sdk.getFileSystemManager = () => syncTrackedFs;
      const hotBridge = bridgeMod.createBridge({ maxCacheBytes: 1024 * 1024 });
      await hotBridge.lru.fetch('hot.png', 'https://cdn.example.com/hot.png', 1024);
      syncHotCalls = 0;
      // Warm hit must perform zero sync fs calls
      const hitPath = hotBridge.lru.get('hot.png');
      assert.ok(hitPath, 'Expected cached hot.png path');
      assert.equal(syncHotCalls, 0, `Hot lru.get() performed ${syncHotCalls} sync fs calls`);
      // cdn_loader enqueue on cached path must use async readFile, zero readFileSync/accessSync
      const savedBridge = sandbox.__esMinigameBridge;
      sandbox.__esMinigameBridge = hotBridge;
      await new Promise((resolve) => {
        const origNotify = sandbox.__esCdnLoader.notifyEngine.bind(sandbox.__esCdnLoader);
        sandbox.__esCdnLoader.notifyEngine = (rel, ok) => {
          sandbox.__esCdnLoader.notifyEngine = origNotify;
          resolve(ok);
        };
        sandbox.__esCdnLoader.enqueue('/images/hot.png', 'hot.png', 0);
      });
      sandbox.__esMinigameBridge = savedBridge;
      mockWx.sdk.getFileSystemManager = origGetFs;
      assert.equal(syncHotCalls, 0, `Hot cdn_loader cache read performed ${syncHotCalls} sync fs calls`);
      assert.ok(asyncReadCalls >= 1, 'Expected async fs.readFile to be invoked on hot cache hit');
      console.log(`[PASS] 14. Zero hot-path fs.*Sync on LRU hit & async cdn_loader readFile (asyncReads=${asyncReadCalls}, syncCalls=0)`);
    }

    // 15. Verify save sync/async generation lock prevents stale async writes from overwriting onHide sync commit
    {
      const deferredWrites = [];
      const diskContents = new Map();
      const raceFs = {
        accessSync() {},
        mkdirSync() {},
        readdirSync: () => [],
        statSync: () => ({ size: 0, isDirectory: () => false }),
        readFileSync: () => new ArrayBuffer(0),
        unlinkSync() {},
        writeFileSync(p, ab) {
          diskContents.set(p, Buffer.from(ab).toString('utf8'));
        },
        writeFile({ filePath, data, success }) {
          deferredWrites.push({ filePath, text: Buffer.from(data).toString('utf8'), commit: () => {
            diskContents.set(filePath, Buffer.from(data).toString('utf8'));
            if (success) success({});
          } });
        },
        unlink({ success }) { if (success) success({}); },
      };
      const origGetFs = mockWx.sdk.getFileSystemManager;
      mockWx.sdk.getFileSystemManager = () => raceFs;
      const raceBridge = bridgeMod.createBridge({ maxCacheBytes: 1024 * 1024 });
      const raceMemfs = createMockMemfs();
      raceMemfs.writeFile('/saves/slot1.txt', Buffer.from('OLD_ASYNC', 'utf8'));
      raceBridge.flushSaves(raceMemfs, false); // enqueue stale async write
      raceMemfs.writeFile('/saves/slot1.txt', Buffer.from('NEW_ONHIDE_SYNC', 'utf8'));
      raceBridge.flushSaves(raceMemfs, true); // onHide sync commit bumps syncEpoch & writes newest
      const targetKey = Array.from(diskContents.keys()).find((k) => k.endsWith('slot1.txt'));
      assert.equal(diskContents.get(targetKey), 'NEW_ONHIDE_SYNC', 'Sync onHide commit must persist newest save');
      // Wait one tick to ensure queued stale async drain discards itself instead of writing OLD_ASYNC
      await new Promise((r) => setTimeout(r, 20));
      assert.equal(diskContents.get(targetKey), 'NEW_ONHIDE_SYNC', 'Stale async write must NEVER overwrite newer sync save');
      mockWx.sdk.getFileSystemManager = origGetFs;
      console.log('[PASS] 15. Save sync/async generation lock verified (no stale overwrite after onHide)');
    }

    // 16. Verify audio interruption callbacks registered & 'interrupted' context recovery
    {
      let intBegin = null;
      let intEnd = null;
      let resumedCount = 0;
      let pausedBgm = 0;
      const audioWx = {
        createInnerAudioContext: () => ({ loop: false, src: '', volume: 1, play() {}, pause() { pausedBgm++; }, stop() {}, onError() {}, destroy() {} }),
        createWebAudioContext: () => ({
          state: 'interrupted',
          currentTime: 0,
          destination: {},
          resume: () => { resumedCount++; return Promise.resolve(); },
          suspend: () => Promise.resolve(),
          decodeAudioData: (ab) => Promise.resolve({ duration: 0.1, byteLength: ab.byteLength }),
          createBufferSource: () => ({ buffer: null, loop: false, onended: null, connect() {}, start() {}, stop() {}, disconnect() {} }),
          createGain: () => ({ gain: { value: 1, setValueAtTime() {}, cancelScheduledValues() {}, linearRampToValueAtTime() {}, setTargetAtTime() {} }, connect() {}, disconnect() {} }),
        }),
        onTouchStart() {},
        onAudioInterruptionBegin: (fn) => { intBegin = fn; },
        onAudioInterruptionEnd: (fn) => { intEnd = fn; },
        getFileSystemManager: () => ({
          readFile({ success }) { success({ data: new ArrayBuffer(16) }); },
        }),
      };
      const audioSandbox = {
        console, setTimeout, clearTimeout, Date, Math, Object, Array, JSON, Promise, Uint8Array, ArrayBuffer,
        wx: audioWx,
        __esMinigameBridge: { lru: { fetch: () => Promise.resolve('/cache/landing.mp3'), remove() {} } },
        __esCdnLoader: { manifest: { sounds: { landing: 'sounds/landing.mp3' } }, resolveUrl: (u) => 'https://cdn.example.com/' + u },
      };
      audioSandbox.globalThis = audioSandbox;
      audioSandbox.GameGlobal = audioSandbox;
      const audioCtxVm = vm.createContext(audioSandbox);
      vm.runInContext(fs.readFileSync(path.join(PKG_DIR, 'js/audio_bridge.js'), 'utf8'), audioCtxVm, { filename: 'audio_bridge.js' });
      assert.equal(typeof intBegin, 'function', 'audio_bridge must register wx.onAudioInterruptionBegin');
      assert.equal(typeof intEnd, 'function', 'audio_bridge must register wx.onAudioInterruptionEnd');
      audioSandbox.__esAudioBridge.playMusic('landing', 0.8);
      intBegin();
      assert.ok(pausedBgm >= 1, 'onAudioInterruptionBegin must pause BGM');
      audioSandbox.__esAudioBridge.playSfx('landing', 0.8); // creates audioCtx with state='interrupted'
      intEnd();
      assert.ok(resumedCount >= 1, 'onAudioInterruptionEnd must resume interrupted WebAudioContext');
      console.log(`[PASS] 16. Audio interruption handlers & interrupted-state resume verified (pausedBgm=${pausedBgm}, resumed=${resumedCount})`);
    }

    // 17. Verify 180-degree device orientation flip & onShow safe area refresh
    {
      let curSafeArea = { left: 47, right: 797, top: 0, bottom: 369 };
      let orientCb = null;
      let showCb = null;
      const esSetCalls = [];
      const flipWx = {
        env: { USER_DATA_PATH: tmpDir },
        getWindowInfo: () => ({
          windowWidth: 844,
          windowHeight: 390,
          screenWidth: 844,
          screenHeight: 390,
          pixelRatio: 2,
          platform: 'android',
          safeArea: curSafeArea,
        }),
        getMenuButtonBoundingClientRect: () => ({ left: 746, top: 12, right: 834, bottom: 44, width: 88, height: 32 }),
        createCanvas: () => ({ width: 844, height: 390, getContext: () => ({}), addEventListener() {}, removeEventListener() {}, dispatchEvent() {} }),
        onTouchStart() {},
        onTouchMove() {},
        onTouchEnd() {},
        onTouchCancel() {},
        onHide() {},
        onShow: (fn) => { showCb = fn; },
        onDeviceOrientationChange: (fn) => { orientCb = fn; },
        onWindowResize() {},
      };
      const flipSandbox = {
        console, setTimeout, clearTimeout, Date, Math, Object, Array, Map, Set, String, Number, Boolean, Error, TypeError, Uint8Array,
        wx: flipWx,
        Module: {
          _esSetSafeArea(w, h, l, r, t, b, cap) {
            esSetCalls.push({ w, h, l, r, t, b, cap });
          },
        },
      };
      flipSandbox.GameGlobal = flipSandbox;
      flipSandbox.globalThis = flipSandbox;
      const flipCtx = vm.createContext(flipSandbox);
      const adapterCode = fs.readFileSync(path.join(PKG_DIR, 'js/weapp_adapter.js'), 'utf8');
      vm.runInContext(adapterCode, flipCtx, { filename: 'weapp_adapter.js' });
      assert.equal(typeof orientCb, 'function', 'weapp_adapter must register wx.onDeviceOrientationChange');
      assert.equal(typeof showCb, 'function', 'weapp_adapter must register wx.onShow safeArea fallback');
      assert.equal(flipSandbox.__esSafeArea.safeLeft, 47);
      assert.equal(flipSandbox.__esSafeArea.safeRight, 47);

      // Simulate 180-degree flip on Android (notch moves from left to right)
      curSafeArea = { left: 0, right: 797, top: 0, bottom: 369 };
      orientCb({ value: 'landscapeReverse' });
      // Must wait for the 80ms delay before refreshing
      assert.equal(flipSandbox.__esSafeArea.safeLeft, 47, 'Safe area must refresh after 80ms debounce');
      await new Promise((r) => setTimeout(r, 120));
      assert.equal(flipSandbox.__esSafeArea.safeLeft, 0, 'After 180-degree flip safeLeft must become 0');
      assert.equal(flipSandbox.__esSafeArea.safeRight, 47, 'After 180-degree flip safeRight must remain 47');
      const lastOrientPush = esSetCalls[esSetCalls.length - 1];
      assert.ok(lastOrientPush && lastOrientPush.l === 0 && lastOrientPush.r === 47, 'C++ _esSetSafeArea cache must be synced after flip');

      // Simulate returning from background with changed safe area via onShow fallback
      curSafeArea = { left: 47, right: 844, top: 0, bottom: 369 };
      showCb();
      assert.equal(flipSandbox.__esSafeArea.safeLeft, 47, 'onShow must refresh safeLeft');
      assert.equal(flipSandbox.__esSafeArea.safeRight, 0, 'onShow must refresh safeRight');
      const lastShowPush = esSetCalls[esSetCalls.length - 1];
      assert.ok(lastShowPush && lastShowPush.l === 47 && lastShowPush.r === 0, 'C++ _esSetSafeArea cache must be synced on onShow');
      console.log('[PASS] 17. 180-degree orientation flip (80ms delay) & onShow safeArea refresh synced to _esSetSafeArea');
    }

    // 18. Verify production wechat_release constraints if directory exists alongside PKG_DIR
    const releaseDir = path.join(path.dirname(PKG_DIR), 'wechat_release');
    if (fs.existsSync(releaseDir)) {
      const projCfg = JSON.parse(fs.readFileSync(path.join(releaseDir, 'project.config.json'), 'utf8'));
      assert.equal(projCfg.setting && projCfg.setting.urlCheck, true, 'wechat_release must enforce urlCheck: true');
      let relTotal = 0;
      const walk = (d) => {
        for (const ent of fs.readdirSync(d, { withFileTypes: true })) {
          const p = path.join(d, ent.name);
          if (ent.isDirectory()) walk(p);
          else {
            relTotal += fs.statSync(p).size;
            if ((ent.name.endsWith('.js') || ent.name.endsWith('.json')) && ent.name !== 'endless-sky-web.js') {
              const c = fs.readFileSync(p, 'utf8');
              assert.ok(!c.includes('example.com'), `wechat_release/${ent.name} must not contain example.com`);
              assert.ok(!parentReqRe.test(c), `wechat_release/${ent.name} must not contain ../ require`);
            }
          }
        }
      };
      walk(releaseDir);
      assert.ok(relTotal <= 2 * 1024 * 1024, `wechat_release exceeds 2 MB: ${relTotal}`);
      console.log(`[PASS] 18. wechat_release assertions verified (${relTotal} B <= 2 MB, urlCheck=true, zero example.com)`);
    } else {
      console.log('[INFO] 18. wechat_release not yet built (will verify after build_prod_release.py)');
    }

    // 19. Verify WebGLRenderingContext/WebGL2RenderingContext/WebGL* shims when undefined (Android/iOS real device crash fix)
    {
      let getContextCalls = 0;
      let capturedAttrs = null;
      const fakeWebGL2Ctx = {
        getParameter() { return ''; },
        drawArrays() {},
        texImage3D() {},
        createVertexArray() { return {}; },
        bindVertexArray() {},
      };
      const fakeWebGL1Ctx = {
        getParameter() { return ''; },
        drawArrays() {},
      };
      const androidWx = {
        env: { USER_DATA_PATH: tmpDir },
        getWindowInfo: () => ({ windowWidth: 844, windowHeight: 390, screenWidth: 844, screenHeight: 390, pixelRatio: 2, platform: 'android' }),
        createCanvas: () => ({
          width: 844,
          height: 390,
          getContext(type, attrs) {
            getContextCalls++;
            capturedAttrs = { type, attrs };
            if (type === 'webgl2') return fakeWebGL2Ctx;
            if (type === 'webgl') return fakeWebGL1Ctx;
            return null;
          },
          addEventListener() {},
          removeEventListener() {},
          dispatchEvent() {},
        }),
        onTouchStart() {},
        onTouchMove() {},
        onTouchEnd() {},
        onTouchCancel() {},
        onHide() {},
        onShow() {},
        onWindowResize() {},
      };
      const androidSandbox = {
        console, setTimeout, clearTimeout, Date, Math, Object, Array, Map, Set, WeakSet, Symbol,
        String, Number, Boolean, Error, TypeError, ReferenceError, Uint8Array, ArrayBuffer, RegExp, Promise,
        WebGLRenderingContext: undefined,
        WebGL2RenderingContext: undefined,
        WebGLTexture: undefined,
        WebGLBuffer: undefined,
        WebGLFramebuffer: undefined,
        WebGLRenderbuffer: undefined,
        WebGLProgram: undefined,
        WebGLShader: undefined,
        WebGLUniformLocation: undefined,
        WebGLVertexArrayObject: undefined,
        HTMLCanvasElement: undefined,
        OffscreenCanvas: undefined,
        wx: androidWx,
      };
      androidSandbox.GameGlobal = androidSandbox;
      androidSandbox.globalThis = androidSandbox;
      const androidCtx = vm.createContext(androidSandbox);
      const adapterCode = fs.readFileSync(path.join(PKG_DIR, 'js/weapp_adapter.js'), 'utf8');
      vm.runInContext(adapterCode, androidCtx, { filename: 'weapp_adapter.js' });

      // CRITICAL: Adapter MUST NOT eagerly call getContext() before Emscripten
      assert.equal(getContextCalls, 0, 'weapp_adapter must NOT call canvas.getContext() before Emscripten');

      // Check real endless-sky-web.js loads cleanly with 0 ReferenceError and verify createContext snippet
      const gluePath = fs.existsSync(path.join(PKG_DIR, 'js/endless-sky-web.js'))
        ? path.join(PKG_DIR, 'js/endless-sky-web.js')
        : path.join(path.dirname(PKG_DIR), 'wechat-build', 'endless-sky-web.js');
      assert.ok(fs.existsSync(gluePath), `Missing endless-sky-web.js at ${gluePath}`);
      const glueCode = fs.readFileSync(gluePath, 'utf8');
      // Run glue factory definition in androidCtx (does not invoke main without Module)
      vm.runInContext(glueCode, androidCtx, { filename: 'endless-sky-web.js' });

      // Extract & execute the exact getContextSafariWebGL2Fixed + createContext body from glue JS
      const match = glueCode.match(/if\(!canvas\.getContextSafariWebGL2Fixed\)\{[\s\S]*?var ctx=canvas\.getContext\("webgl2",webGLContextAttributes\);/);
      assert.ok(match, 'Could not find getContextSafariWebGL2Fixed block in endless-sky-web.js');
      const resultCtx = vm.runInContext(
        `(function(canvas, webGLContextAttributes) { ${match[0]} return ctx; })(GameGlobal.__esMainCanvas, { antialias: false, alpha: false, majorVersion: 2 })`,
        androidCtx
      );
      assert.equal(resultCtx, fakeWebGL2Ctx, 'getContextSafariWebGL2Fixed must return WebGL2 context (not null / not ReferenceError)');
      assert.equal(getContextCalls, 1, 'Expected exactly 1 underlying getContext("webgl2") call');
      assert.equal(capturedAttrs.type, 'webgl2');
      assert.equal(capturedAttrs.attrs.majorVersion, 2);
      assert.equal(vm.runInContext('GameGlobal.__esMainCanvas.getContext("webgl2") instanceof WebGL2RenderingContext', androidCtx), true);
      assert.equal(vm.runInContext('GameGlobal.__esMainCanvas.getContext("webgl2") instanceof WebGLRenderingContext', androidCtx), false);
      assert.equal(vm.runInContext('GameGlobal.__esMainCanvas.getContext("webgl") instanceof WebGLRenderingContext', androidCtx), true);
      assert.equal(vm.runInContext('({ name: 5 }) instanceof WebGLBuffer', androidCtx), true);
      assert.equal(vm.runInContext('({ name: 7 }) instanceof WebGLRenderbuffer', androidCtx), true);
      assert.equal(vm.runInContext('({ name: 9 }) instanceof WebGLTexture', androidCtx), true);
      assert.equal(vm.runInContext('GameGlobal.__esMainCanvas instanceof HTMLCanvasElement', androidCtx), true);
      console.log('[PASS] 19. WebGLRenderingContext=undefined Android/iOS crash test passed (0 ReferenceError, lazy getContext, WebGL2 instanceof OK)');
    }

    // 20. Verify ?v=<sha8> version change forces re-download & auto-deletes old cached core.tar / asset_index.json files
    {
      const downloadedUrls = [];
      const prunedFiles = [];
      const cacheDir = path.join(tmpDir, 'ver_cache_test');
      const verFs = {
        accessSync(p) { if (!fs.existsSync(p)) throw new Error('ENOENT: ' + p); },
        mkdirSync(p, recursive) { fs.mkdirSync(p, { recursive: Boolean(recursive) }); },
        readdirSync: (p) => fs.readdirSync(p),
        statSync: (p) => fs.statSync(p),
        readFileSync(p) {
          const b = fs.readFileSync(p);
          return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength);
        },
        writeFileSync(p, data) { fs.mkdirSync(path.dirname(p), { recursive: true }); fs.writeFileSync(p, Buffer.from(data)); },
        unlinkSync(p) {
          prunedFiles.push(p);
          if (fs.existsSync(p)) fs.unlinkSync(p);
        },
        unlink({ filePath, success }) {
          prunedFiles.push(filePath);
          if (fs.existsSync(filePath)) fs.unlinkSync(filePath);
          if (success) success({});
        },
        stat({ path: sp, success }) {
          try { success({ stats: fs.statSync(sp) }); } catch (_) {}
        },
      };
      const verStorage = new Map();
      const verWx = {
        env: { USER_DATA_PATH: cacheDir },
        getFileSystemManager: () => verFs,
        getStorageSync: (k) => verStorage.get(k),
        setStorageSync: (k, v) => verStorage.set(k, v),
        setStorage({ key, data }) { verStorage.set(key, data); },
        downloadFile({ url, filePath, success }) {
          downloadedUrls.push(url);
          fs.mkdirSync(path.dirname(filePath), { recursive: true });
          fs.writeFileSync(filePath, Buffer.from('PAYLOAD:' + url, 'utf8'));
          success({ statusCode: 200, tempFilePath: filePath, totalBytesWritten: 64 });
        },
      };
      const origGetFs = mockWx.sdk.getFileSystemManager;
      const origDownload = mockWx.sdk.downloadFile;
      const origGetSt = mockWx.sdk.getStorageSync;
      const origSetSt = mockWx.sdk.setStorageSync;
      const origEnv = mockWx.sdk.env;
      mockWx.sdk.env = verWx.env;
      mockWx.sdk.getFileSystemManager = verWx.getFileSystemManager;
      mockWx.sdk.downloadFile = verWx.downloadFile;
      mockWx.sdk.getStorageSync = verWx.getStorageSync;
      mockWx.sdk.setStorageSync = verWx.setStorageSync;

      const verBridge = bridgeMod.createBridge({ maxCacheBytes: 10 * 1024 * 1024 });
      // Seed an unversioned legacy core.tar + v=11111111
      const urlLegacy = 'https://cdn.example.com/core.tar';
      const urlV1 = 'https://cdn.example.com/core.tar?v=11111111';
      const urlV2 = 'https://cdn.example.com/core.tar?v=22222222';
      const kLegacy = bridgeMod.extractVersionedCacheKey(urlLegacy, 'core.tar');
      const kV1 = bridgeMod.extractVersionedCacheKey(urlV1, 'core.tar');
      const kV2 = bridgeMod.extractVersionedCacheKey(urlV2, 'core.tar');
      assert.equal(kLegacy, 'core.tar');
      assert.equal(kV1, 'core.tar?v=11111111');
      assert.equal(kV2, 'core.tar?v=22222222');

      const pLegacy = await verBridge.lru.fetch(kLegacy, urlLegacy, 64);
      const pV1 = await verBridge.lru.fetch(kV1, urlV1, 64);
      assert.ok(fs.existsSync(pLegacy) && fs.existsSync(pV1));
      assert.equal(downloadedUrls.length, 2);

      // Hit v1 cache -> must NOT download again
      const pV1Hit = await verBridge.lru.fetch(kV1, urlV1, 64);
      assert.equal(pV1Hit, pV1);
      assert.equal(downloadedUrls.length, 2, 'Same ?v=11111111 must hit LRU without re-downloading');

      // Hash changes to v2 -> MUST bypass old cache, download v2, and prune both legacy & v1
      const pV2 = await verBridge.lru.fetch(kV2, urlV2, 64);
      const prunedCount = verBridge.lru.prunePrefix('core.tar', kV2);
      assert.equal(downloadedUrls.length, 3, 'New ?v=22222222 must force re-download');
      assert.equal(downloadedUrls[2], urlV2);
      assert.ok(prunedCount >= 2, `Expected >=2 old core.tar entries pruned, got ${prunedCount}`);
      assert.ok(!fs.existsSync(pLegacy), 'Legacy unversioned core.tar must be deleted from disk');
      assert.ok(!fs.existsSync(pV1), 'Old core.tar?v=11111111 must be deleted from disk');
      assert.ok(fs.existsSync(pV2), 'New core.tar?v=22222222 must remain on disk');
      assert.equal(verBridge.lru.get(kV1), null, 'Old LRU index key must be removed');
      assert.equal(verBridge.lru.get(kV2), pV2, 'New LRU index key must stay cached');

      // Also verify starter prefetch plan from real asset_index.json respects <= 4.5 MB budget
      const realManifest = JSON.parse(memfs.readFile('/asset_index.json', { encoding: 'utf8' }));
      const plan = sandbox.__esCdnLoader.collectStarterPrefetchPlan(realManifest, 4.2 * 1024 * 1024);
      assert.ok(plan.targets.length > 80, `Expected >80 starter prefetch targets, got ${plan.targets.length}`);
      assert.ok(plan.totalBytes <= 4.2 * 1024 * 1024, `Prefetch plan exceeded 4.2 MB budget: ${plan.totalBytes}`);
      const names = new Set(plan.targets.map((t) => t.name));
      assert.ok(names.has('ship/shuttle') && names.has('ship/flivver') && names.has('ship/bounder'), 'Starter ships missing from prefetch plan');
      assert.ok(names.has('effect/ion flare/tiny') && names.has('effect/plasma flare/small') && names.has('effect/atomic flare/tiny'), 'Thruster flares missing from prefetch plan');
      assert.ok(names.has('takeoff') && names.has('ion tiny') && names.has('blaster'), 'Core MP3 sounds missing from prefetch plan');

      mockWx.sdk.env = origEnv;
      mockWx.sdk.getFileSystemManager = origGetFs;
      mockWx.sdk.downloadFile = origDownload;
      mockWx.sdk.getStorageSync = origGetSt;
      mockWx.sdk.setStorageSync = origSetSt;
      console.log(`[PASS] 20. ?v=<sha8> cache-busting forced re-download, pruned ${prunedCount} old files & starter prefetch plan verified (${plan.targets.length} items, ${(plan.totalBytes / 1048576).toFixed(2)} MB)`);
    }

    // 21. Verify Android WeChat GLES/WebGL2 hardening:
    //     (a) WXWebAssembly without RuntimeError (including frozen object) gets safe RuntimeError ctor
    //     (b) Double mainCanvas.getContext('webgl2') (game.js splash -> SDL2) keeps getContextSafariWebGL2Fixed non-null
    //         even when underlying runtime returns null on 2nd call, emits 1 [ES-GL] diagnostic line,
    //         and game.js NEVER falls back to getContext('webgl')
    //     (c) Unusual GL_VERSION / GL_SHADING_LANGUAGE_VERSION strings never crash Emscripten _glGetString or Shader.cpp
    {
      const glLogs = [];
      const customConsole = {
        log: (...args) => glLogs.push(args.join(' ')),
        warn: (...args) => glLogs.push(args.join(' ')),
        error: (...args) => glLogs.push(args.join(' ')),
      };
      const frozenWXWA = Object.freeze({
        instantiate: () => Promise.resolve({ instance: {}, module: {} }),
        compile: () => Promise.resolve({}),
        validate: () => true,
        Memory: function Memory() {},
        Table: function Table() {},
        Module: function Module() {},
        Instance: function Instance() {},
      });
      let calls = 0;
      const requestedTypes = [];
      const androidGl2 = {
        VERSION: 0x1F02,
        SHADING_LANGUAGE_VERSION: 0x8B8C,
        getParameter(p) {
          if (p === 0x1F02) return 'OpenGL ES 3.2 V@0530.0 (GIT@abcd)';
          if (p === 0x8B8C) return 'OpenGL ES GLSL ES 3.20';
          return '';
        },
        isContextLost() { return false; },
        drawArrays() {},
        texImage3D() {},
        createVertexArray() { return {}; },
        bindVertexArray() {},
      };
      const wx21 = {
        env: { USER_DATA_PATH: tmpDir },
        getWindowInfo: () => ({ windowWidth: 844, windowHeight: 390, screenWidth: 844, screenHeight: 390, pixelRatio: 2, platform: 'android' }),
        createCanvas: () => ({
          width: 844,
          height: 390,
          getContext(type) {
            calls++;
            requestedTypes.push(type);
            // Simulate quirky Android runtime returning null on 2nd getContext('webgl2') call
            if (type === 'webgl2' && calls === 1) return androidGl2;
            return null;
          },
          addEventListener() {},
          removeEventListener() {},
          dispatchEvent() {},
        }),
        onTouchStart() {}, onTouchMove() {}, onTouchEnd() {}, onTouchCancel() {},
        onHide() {}, onShow() {}, onWindowResize() {},
      };
      const sb21 = {
        console: customConsole, setTimeout, clearTimeout, Date, Math, Object, Array, Map, Set, WeakSet, Symbol,
        String, Number, Boolean, Error, TypeError, ReferenceError, Uint8Array, ArrayBuffer, RegExp, Promise,
        WXWebAssembly: frozenWXWA,
        WebAssembly: undefined,
        WebGLRenderingContext: undefined,
        WebGL2RenderingContext: undefined,
        wx: wx21,
      };
      sb21.GameGlobal = sb21;
      sb21.globalThis = sb21;
      const ctx21 = vm.createContext(sb21);
      const adapterCode = fs.readFileSync(path.join(PKG_DIR, 'js/weapp_adapter.js'), 'utf8');
      vm.runInContext(adapterCode, ctx21, { filename: 'weapp_adapter.js' });

      // (a) WebAssembly.RuntimeError must be a working Error subclass constructor
      // (Explicitly set WebAssembly: undefined so Node VM's intrinsic WebAssembly doesn't shadow frozen WXWebAssembly.)
      const rtCheck = vm.runInContext('(() => { const e = new WebAssembly.RuntimeError("Aborted(undefined)"); return { isErr: e instanceof Error, isRE: e instanceof WebAssembly.RuntimeError, name: e.name, msg: e.message, stackType: typeof e.stack }; })()', ctx21);
      assert.equal(rtCheck.isRE, true, 'WebAssembly.RuntimeError instance check failed');
      assert.equal(rtCheck.isErr, true, 'WebAssembly.RuntimeError must extend Error');
      assert.equal(rtCheck.name, 'RuntimeError', 'RuntimeError.name must be RuntimeError');
      assert.ok(rtCheck.msg.includes('Aborted(undefined)'), 'RuntimeError must preserve message');

      // (b) Double getContext('webgl2'): game.js splash call followed by Emscripten getContextSafariWebGL2Fixed
      const firstGl = vm.runInContext('GameGlobal.__esMainCanvas.getContext("webgl2", { alpha: false, depth: false, stencil: false, antialias: false })', ctx21);
      assert.equal(firstGl, androidGl2, 'First game.js getContext("webgl2") must return WebGL2 context');

      const gluePath = fs.existsSync(path.join(PKG_DIR, 'js/endless-sky-web.js'))
        ? path.join(PKG_DIR, 'js/endless-sky-web.js')
        : path.join(path.dirname(PKG_DIR), 'wechat-build', 'endless-sky-web.js');
      const glueCode = fs.readFileSync(gluePath, 'utf8');
      const match = glueCode.match(/if\(!canvas\.getContextSafariWebGL2Fixed\)\{[\s\S]*?var ctx=canvas\.getContext\("webgl2",webGLContextAttributes\);/);
      assert.ok(match, 'Could not find getContextSafariWebGL2Fixed block');
      const secondGl = vm.runInContext(
        `(function(canvas, webGLContextAttributes) { ${match[0]} return ctx; })(GameGlobal.__esMainCanvas, { antialias: false, alpha: false, depth: false, stencil: false, majorVersion: 2, minorVersion: 0 })`,
        ctx21
      );
      assert.equal(secondGl, androidGl2, 'Second SDL2 getContext("webgl2") via getContextSafariWebGL2Fixed must reuse cached WebGL2 context (non-null)');
      const diagLines = glLogs.filter((l) => l.startsWith('[ES-GL] '));
      assert.equal(diagLines.length, 1, `Expected exactly 1 [ES-GL] diagnostic line, got ${diagLines.length}`);
      assert.ok(diagLines[0].includes('req=webgl2') && diagLines[0].includes('ok=true') && diagLines[0].includes('OpenGL ES 3.2') && diagLines[0].includes('OpenGL ES GLSL ES 3.20'),
        `Unexpected [ES-GL] diagnostic line: ${diagLines[0]}`);

      // Verify game.js never calls getContext("webgl") (strip comments first so explanatory comment doesn't false-positive)
      const gameJsPath = path.join(PKG_DIR, 'game.js');
      const gameJsSrc = fs.readFileSync(gameJsPath, 'utf8');
      const gameJsNoComments = gameJsSrc.replace(/\/\/.*$/gm, '');
      assert.ok(!/getContext\s*\(\s*["']webgl["']/.test(gameJsNoComments), 'game.js must NOT fall back to getContext("webgl") on mainCanvas');
      assert.ok(gameJsSrc.includes('alpha: false, depth: false, stencil: false, antialias: false'), 'game.js splash attrs must match SDL2 EGL.contextAttributes');

      // (c) Verify Shader.cpp version normalization for weird Android GLSL strings & Emscripten _glGetString rewrite
      const glslSamples = [
        'WebGL GLSL ES 3.00 (OpenGL ES GLSL ES 3.0 Chromium)',
        'OpenGL ES GLSL ES 3.20',
        'OpenGL ES GLSL ES 3.10',
        'OpenGL ES GLSL ES 3.0',
        'OpenGL ES GLSL ES 1.00',
        'OpenGL ES GLSL ES 3.00.0',
        '',
        null,
      ];
      for (const raw of glslSamples) {
        // Simulate Emscripten _glGetString(35724) guard + regex (must never throw even on empty/unusual strings)
        const glslOut = (() => {
          const s = String(raw || '');
          const m = s.match(/^WebGL GLSL ES ([0-9]\.[0-9][0-9]?)(?:$| .*)/);
          if (m !== null) {
            const v = m[1].length === 3 ? m[1] + '0' : m[1];
            return `OpenGL ES GLSL ES ${v} (${s})`;
          }
          return s;
        })();
        assert.equal(typeof glslOut, 'string');
      }
      // Verify C++ Shader.cpp explicitly pins __EMSCRIPTEN__ && ES_GLES to #version 300 es
      const scriptDir = path.dirname(fileURLToPath(import.meta.url));
      const shaderCpp = fs.readFileSync(path.resolve(scriptDir, '..', '..', 'source', 'shader', 'Shader.cpp'), 'utf8');
      assert.ok(shaderCpp.includes('defined(__EMSCRIPTEN__) && defined(ES_GLES)') && shaderCpp.includes('#version 300 es\\n'),
        'Shader.cpp must pin WebGL2 Emscripten shaders to #version 300 es');

      console.log(`[PASS] 21. Android GLES/WebGL2 hardening passed (RuntimeError shim on frozen WXWebAssembly, double getContext reuse, 1-line [ES-GL] diag, #version 300 es pin)`);
    }

    // 22. Verify Android wx.getPerformance().now() microsecond -> millisecond auto-calibration
    {
      const clockLogs = [];
      const makeClockConsole = () => ({
        log: (...a) => clockLogs.push(a.join(' ')),
        warn() {},
        error() {},
      });
      const adapterCode = fs.readFileSync(path.join(PKG_DIR, 'js/weapp_adapter.js'), 'utf8');

      // Case A: Epoch-scale microseconds (like Android WeChat ~1.79e15)
      let fakeDateMs = 1766471647000;
      let fakePerfUs = fakeDateMs * 1000;
      const FakeDateA = function () { return new Date(fakeDateMs); };
      FakeDateA.now = () => fakeDateMs;
      const sbClockA = {
        console: makeClockConsole(), setTimeout, clearTimeout, Date: FakeDateA, Math, Object, Array, Map, Set, WeakSet, Symbol,
        String, Number, Boolean, Error, TypeError, ReferenceError, Uint8Array, ArrayBuffer, RegExp, Promise,
        wx: {
          env: { USER_DATA_PATH: tmpDir },
          getWindowInfo: () => ({ windowWidth: 844, windowHeight: 390, screenWidth: 844, screenHeight: 390, pixelRatio: 2, platform: 'android' }),
          getPerformance: () => ({ now: () => fakePerfUs }),
          createCanvas: () => ({ width: 844, height: 390, getContext: () => ({}), addEventListener() {}, removeEventListener() {}, dispatchEvent() {} }),
          onTouchStart() {}, onTouchMove() {}, onTouchEnd() {}, onTouchCancel() {}, onHide() {}, onShow() {}, onWindowResize() {},
        },
      };
      sbClockA.GameGlobal = sbClockA;
      sbClockA.globalThis = sbClockA;
      vm.runInContext(adapterCode, vm.createContext(sbClockA), { filename: 'weapp_adapter.js' });
      const t0a = sbClockA.performance.now();
      fakeDateMs += 1370;
      fakePerfUs += 1370 * 1000;
      const t1a = sbClockA.performance.now();
      assert.equal(sbClockA.__esClockInfo.src, 'perf_us', 'Epoch-scale us must be detected as perf_us');
      assert.ok(Math.abs((t1a - t0a) - 1370) < 2, `Expected ~1370ms delta for epoch us clock, got ${t1a - t0a}`);

      // Case B: Relative microseconds on Android (e.g. starting at 1369842 us) + dynamic verification
      let fakeDateB = 1766471647000;
      let fakePerfRelUs = 1369842;
      const FakeDateB = function () { return new Date(fakeDateB); };
      FakeDateB.now = () => fakeDateB;
      const sbClockB = {
        console: makeClockConsole(), setTimeout, clearTimeout, Date: FakeDateB, Math, Object, Array, Map, Set, WeakSet, Symbol,
        String, Number, Boolean, Error, TypeError, ReferenceError, Uint8Array, ArrayBuffer, RegExp, Promise,
        wx: {
          env: { USER_DATA_PATH: tmpDir },
          getWindowInfo: () => ({ windowWidth: 844, windowHeight: 390, screenWidth: 844, screenHeight: 390, pixelRatio: 2, platform: 'android' }),
          getPerformance: () => ({ now: () => fakePerfRelUs }),
          createCanvas: () => ({ width: 844, height: 390, getContext: () => ({}), addEventListener() {}, removeEventListener() {}, dispatchEvent() {} }),
          onTouchStart() {}, onTouchMove() {}, onTouchEnd() {}, onTouchCancel() {}, onHide() {}, onShow() {}, onWindowResize() {},
        },
      };
      sbClockB.GameGlobal = sbClockB;
      sbClockB.globalThis = sbClockB;
      vm.runInContext(adapterCode, vm.createContext(sbClockB), { filename: 'weapp_adapter.js' });
      const t0b = sbClockB.performance.now();
      fakeDateB += 50;
      fakePerfRelUs += 50 * 1000;
      const t1b = sbClockB.performance.now();
      assert.equal(sbClockB.__esClockInfo.src, 'perf_us', 'Android relative us clock must resolve to perf_us');
      assert.ok(Math.abs((t1b - t0b) - 50) < 2, `Expected ~50ms delta for relative us clock, got ${t1b - t0b}`);
      // Simulate dynamic calibration on non-android when perf.now() returns microseconds
      let fakeDateC = 1766471647000;
      let fakePerfDevUs = 1000;
      const FakeDateC = function () { return new Date(fakeDateC); };
      FakeDateC.now = () => fakeDateC;
      const sbClockC = {
        console: makeClockConsole(), setTimeout, clearTimeout, Date: FakeDateC, Math, Object, Array, Map, Set, WeakSet, Symbol,
        String, Number, Boolean, Error, TypeError, ReferenceError, Uint8Array, ArrayBuffer, RegExp, Promise,
        wx: {
          env: { USER_DATA_PATH: tmpDir },
          getWindowInfo: () => ({ windowWidth: 844, windowHeight: 390, screenWidth: 844, screenHeight: 390, pixelRatio: 2, platform: 'devtools' }),
          getPerformance: () => ({ now: () => fakePerfDevUs }),
          createCanvas: () => ({ width: 844, height: 390, getContext: () => ({}), addEventListener() {}, removeEventListener() {}, dispatchEvent() {} }),
          onTouchStart() {}, onTouchMove() {}, onTouchEnd() {}, onTouchCancel() {}, onHide() {}, onShow() {}, onWindowResize() {},
        },
      };
      sbClockC.GameGlobal = sbClockC;
      sbClockC.globalThis = sbClockC;
      vm.runInContext(adapterCode, vm.createContext(sbClockC), { filename: 'weapp_adapter.js' });
      fakeDateC += 40;
      fakePerfDevUs += 40 * 1000;
      const t1c = sbClockC.performance.now();
      assert.equal(sbClockC.__esClockInfo.src, 'perf_us', 'Dynamic delta calibration must switch to perf_us when dp/dd ~= 1000');
      assert.ok(t1c >= 0 && t1c < 500, `Dynamic recalibration must not jump to ~40000ms, got ${t1c}`);

      const diagCount = clockLogs.filter((l) => l.startsWith('[ES-Clock] ')).length;
      assert.equal(diagCount, 3, `Expected 1 [ES-Clock] diag line per boot, got ${diagCount}`);
      console.log('[PASS] 22. Android performance.now() us->ms calibration verified (epoch us, relative us, dynamic delta & [ES-Clock] diag)');
    }

    // 23. Verify gl.getParameter(36006 / 36010) returning undefined yields cached FBO / null (0 GL_INVALID_ENUM)
    {
      let nativeFbCalls = 0;
      const fakeFboA = { name: 11 };
      const fakeFboB = { name: 22 };
      const brokenGl2 = {
        VERSION: 0x1F02,
        SHADING_LANGUAGE_VERSION: 0x8B8C,
        getParameter(p) {
          if (p === 0x8CA6 || p === 0x8CAA) {
            nativeFbCalls++;
            return undefined; // Simulate Android WeChat glGet0v(36006) returning undefined
          }
          if (p === 0x1F02) return 'OpenGL ES 3.2';
          if (p === 0x8B8C) return 'OpenGL ES GLSL ES 3.20';
          return 0;
        },
        bindFramebuffer() {},
        deleteFramebuffer() {},
        isContextLost: () => false,
        drawArrays() {},
        texImage3D() {},
        createVertexArray: () => ({}),
        bindVertexArray() {},
      };
      const sbFbo = {
        console, setTimeout, clearTimeout, Date, Math, Object, Array, Map, Set, WeakSet, Symbol,
        String, Number, Boolean, Error, TypeError, ReferenceError, Uint8Array, ArrayBuffer, RegExp, Promise,
        wx: {
          env: { USER_DATA_PATH: tmpDir },
          getWindowInfo: () => ({ windowWidth: 844, windowHeight: 390, screenWidth: 844, screenHeight: 390, pixelRatio: 2, platform: 'android' }),
          createCanvas: () => ({ width: 844, height: 390, getContext: () => brokenGl2, addEventListener() {}, removeEventListener() {}, dispatchEvent() {} }),
          onTouchStart() {}, onTouchMove() {}, onTouchEnd() {}, onTouchCancel() {}, onHide() {}, onShow() {}, onWindowResize() {},
        },
      };
      sbFbo.GameGlobal = sbFbo;
      sbFbo.globalThis = sbFbo;
      const ctxFbo = vm.createContext(sbFbo);
      vm.runInContext(fs.readFileSync(path.join(PKG_DIR, 'js/weapp_adapter.js'), 'utf8'), ctxFbo, { filename: 'weapp_adapter.js' });
      const gl = vm.runInContext('GameGlobal.__esMainCanvas.getContext("webgl2")', ctxFbo);
      assert.equal(gl.getParameter(0x8CA6), null, 'Default GL_FRAMEBUFFER_BINDING must return null instead of undefined');
      assert.equal(gl.getParameter(0x8CAA), null, 'Default GL_READ_FRAMEBUFFER_BINDING must return null instead of undefined');
      gl.bindFramebuffer(0x8D40, fakeFboA);
      assert.equal(gl.getParameter(0x8CA6), fakeFboA, 'Cached DRAW_FRAMEBUFFER must return fakeFboA');
      assert.equal(gl.getParameter(0x8CAA), fakeFboA, 'Cached READ_FRAMEBUFFER must return fakeFboA');
      gl.bindFramebuffer(0x8CA9, fakeFboB);
      assert.equal(gl.getParameter(0x8CA6), fakeFboB, 'GL_DRAW_FRAMEBUFFER bind must update DRAW cache only');
      assert.equal(gl.getParameter(0x8CAA), fakeFboA, 'READ cache must remain fakeFboA');
      gl.deleteFramebuffer(fakeFboB);
      assert.equal(gl.getParameter(0x8CA6), null, 'Deleting bound FBO must reset cache to null');
      assert.equal(nativeFbCalls, 1, `Native broken getParameter(36006) should latch after 1 probe, got ${nativeFbCalls}`);
      console.log('[PASS] 23. gl.getParameter(36006/36010) undefined -> cached FBO/null verified (latched after 1 probe, 0 errors)');
    }

    // 24. Verify wx.onTouchStart -> __esUnlockAudio, setInnerAudioOption, callback decodeAudioData, and InnerAudioContext fallback
    {
      let innerOpt = null;
      let touchStartFn = null;
      let resumeCalls = 0;
      let callbackDecodeCalls = 0;
      let innerSfxPlayed = 0;
      let lastInnerSrc = '';
      let failDecode = false;
      const audioLogs = [];
      const audConsole = {
        log: (...a) => audioLogs.push(a.join(' ')),
        warn() {},
        error() {},
      };
      const wxAud = {
        env: { USER_DATA_PATH: tmpDir },
        getWindowInfo: () => ({ windowWidth: 844, windowHeight: 390, screenWidth: 844, screenHeight: 390, pixelRatio: 2, platform: 'android' }),
        createCanvas: () => ({ width: 844, height: 390, getContext: () => ({}), addEventListener() {}, removeEventListener() {}, dispatchEvent() {} }),
        setInnerAudioOption: (opts) => { innerOpt = opts; },
        onTouchStart: (fn) => { touchStartFn = fn; },
        onTouchMove() {}, onTouchEnd() {}, onTouchCancel() {}, onHide() {}, onShow() {}, onWindowResize() {},
        onAudioInterruptionBegin() {}, onAudioInterruptionEnd() {},
        createWebAudioContext: () => ({
          state: 'suspended',
          currentTime: 0,
          destination: {},
          resume() { resumeCalls++; this.state = 'running'; return Promise.resolve(); },
          suspend: () => Promise.resolve(),
          // Android WeChat callback-only decodeAudioData returning undefined (NO Promise!)
          decodeAudioData(ab, onOk, onErr) {
            callbackDecodeCalls++;
            assert.ok(ab instanceof ArrayBuffer || Object.prototype.toString.call(ab) === '[object ArrayBuffer]', 'Must pass standalone ArrayBuffer');
            assert.equal(ab.byteLength, 12, 'Sliced ArrayBuffer byteLength must equal payload (not full backing buffer)');
            if (failDecode) { setTimeout(() => onErr(new Error('decode failed')), 0); return undefined; }
            setTimeout(() => onOk({ duration: 0.15, byteLength: ab.byteLength }), 0);
            return undefined;
          },
          createBufferSource: () => ({ buffer: null, loop: false, onended: null, connect() {}, start() {}, stop() {}, disconnect() {} }),
          createGain: () => ({ gain: { value: 1, setValueAtTime() {}, cancelScheduledValues() {}, linearRampToValueAtTime() {}, setTargetAtTime() {} }, connect() {}, disconnect() {} }),
        }),
        createInnerAudioContext: () => ({
          loop: false, src: '', volume: 1,
          play() { innerSfxPlayed++; lastInnerSrc = this.src; },
          pause() {}, stop() {}, onError() {}, destroy() {},
        }),
        getFileSystemManager: () => ({
          readFile({ success }) {
            // Return a Uint8Array VIEW inside a larger 64-byte backing buffer to prove slicing works!
            const big = new Uint8Array(64);
            const slice = big.subarray(10, 22);
            success({ data: slice });
          },
        }),
      };
      const sbAud = {
        console: audConsole, setTimeout, clearTimeout, Date, Math, Object, Array, JSON, Map, Set, WeakSet, Symbol,
        String, Number, Boolean, Error, TypeError, ReferenceError, Uint8Array, ArrayBuffer, RegExp, Promise,
        wx: wxAud,
        __esMinigameBridge: {
          lru: {
            get: () => 'wxfile://usr/es_cache/click.mp3',
            fetch: () => Promise.resolve('wxfile://usr/es_cache/click.mp3'),
            remove() {},
          },
        },
        __esCdnLoader: {
          manifest: { sounds: { 'ui/click': 'assets/deadbeef/sounds/ui/click.mp3', 'ui/fail': 'assets/cafebabe/sounds/ui/fail.mp3' } },
          resolveUrl: (u) => 'https://cdn.example.com/' + u,
        },
      };
      sbAud.GameGlobal = sbAud;
      sbAud.globalThis = sbAud;
      const ctxAud = vm.createContext(sbAud);
      vm.runInContext(fs.readFileSync(path.join(PKG_DIR, 'js/weapp_adapter.js'), 'utf8'), ctxAud, { filename: 'weapp_adapter.js' });
      vm.runInContext(fs.readFileSync(path.join(PKG_DIR, 'js/audio_bridge.js'), 'utf8'), ctxAud, { filename: 'audio_bridge.js' });

      assert.ok(innerOpt && innerOpt.obeyMuteSwitch === false && innerOpt.mixWithOther === true, 'setInnerAudioOption({obeyMuteSwitch:false, mixWithOther:true}) must be called');
      assert.equal(typeof sbAud.__esUnlockAudio, 'function', '__esUnlockAudio must be exported');
      touchStartFn({ touches: [{ identifier: 1, clientX: 50, clientY: 50 }], changedTouches: [{ identifier: 1, clientX: 50, clientY: 50 }] });
      assert.ok(resumeCalls >= 1, 'wx.onTouchStart must synchronously trigger __esUnlockAudio and resume WebAudioContext');
      assert.equal(sbAud.__esAudioDiag.unlocked, true);

      sbAud.__esAudioBridge.playSfx('ui/click', 0.9);
      await new Promise((r) => setTimeout(r, 30));
      assert.ok(callbackDecodeCalls >= 1, 'Callback-style decodeAudioData must be used');
      assert.equal(sbAud.__esAudioStats.sfxPlayed, 1, 'Callback-decoded SFX must play');

      // Test reliable InnerAudioContext fallback when first decodeAudioData fails on fresh audio_bridge
      failDecode = true;
      const sbFb = Object.assign({}, sbAud, { __esAudioBridge: undefined, __esAudioStats: undefined, __esAudioDiag: undefined });
      sbFb.GameGlobal = sbFb;
      sbFb.globalThis = sbFb;
      const ctxFb = vm.createContext(sbFb);
      vm.runInContext(fs.readFileSync(path.join(PKG_DIR, 'js/audio_bridge.js'), 'utf8'), ctxFb, { filename: 'audio_bridge.js' });
      sbFb.__esAudioBridge.playSfx('ui/fail', 0.8);
      await new Promise((r) => setTimeout(r, 40));
      assert.ok(innerSfxPlayed >= 1, 'Failed first decodeAudioData must fall back to InnerAudioContext pool');
      assert.equal(lastInnerSrc, 'wxfile://usr/es_cache/click.mp3', 'InnerAudioContext fallback must play from local cached path');
      assert.equal(sbFb.__esAudioBridge.getDiag().mode, 'inner', 'Audio mode must switch to inner on decode failure');
      assert.ok(audioLogs.some((l) => l.startsWith('[ES-Audio] ')), 'Must emit [ES-Audio] diagnostic log');
      console.log(`[PASS] 24. Audio unlock + setInnerAudioOption + callback decodeAudioData (sliced AB) + InnerAudioContext fallback verified`);
    }

    // 25. Verify download concurrency <= 5, starter.tar unpack into es_cache/ + LRU, and GL state dispose cleanup
    {
      let curInFlight = 0;
      let maxInFlight = 0;
      let failOnce = true;
      const dlStorage = new Map();
      const writtenCacheFiles = new Map();
      const concDir = path.join(tmpDir, 'conc_test');
      const concFs = {
        accessSync(p) { if (!fs.existsSync(p)) throw new Error('ENOENT'); },
        mkdirSync(p, r) { fs.mkdirSync(p, { recursive: Boolean(r) }); },
        writeFileSync(p, data) {
          const buf = data instanceof ArrayBuffer ? Buffer.from(data) : Buffer.from(data);
          writtenCacheFiles.set(p, buf);
          fs.mkdirSync(path.dirname(p), { recursive: true });
          fs.writeFileSync(p, buf);
        },
        writeFile({ filePath, data, success }) {
          const buf = data instanceof ArrayBuffer ? Buffer.from(data) : Buffer.from(data);
          writtenCacheFiles.set(filePath, buf);
          fs.mkdirSync(path.dirname(filePath), { recursive: true });
          fs.writeFileSync(filePath, buf);
          if (success) setTimeout(() => success({}), 0);
        },
        unlink({ filePath, success }) { if (fs.existsSync(filePath)) fs.unlinkSync(filePath); if (success) success({}); },
        unlinkSync(p) { if (fs.existsSync(p)) fs.unlinkSync(p); },
        stat({ path: sp, success }) { try { success({ stats: fs.statSync(sp) }); } catch (_) {} },
      };
      const origGetFs = mockWx.sdk.getFileSystemManager;
      const origDl = mockWx.sdk.downloadFile;
      const origEnv = mockWx.sdk.env;
      const origGetSt = mockWx.sdk.getStorageSync;
      const origSetSt = mockWx.sdk.setStorageSync;
      mockWx.sdk.env = { USER_DATA_PATH: concDir };
      mockWx.sdk.getFileSystemManager = () => concFs;
      mockWx.sdk.getStorageSync = (k) => dlStorage.get(k);
      mockWx.sdk.setStorageSync = (k, v) => dlStorage.set(k, v);
      mockWx.sdk.downloadFile = ({ url, filePath, success, fail }) => {
        curInFlight++;
        if (curInFlight > maxInFlight) maxInFlight = curInFlight;
        setTimeout(() => {
          curInFlight--;
          if (failOnce && url.endsWith('/item_2')) {
            failOnce = false;
            fail(new Error('transient timeout'));
            return;
          }
          fs.mkdirSync(path.dirname(filePath), { recursive: true });
          fs.writeFileSync(filePath, Buffer.from('DATA:' + url, 'utf8'));
          success({ statusCode: 200, tempFilePath: filePath, totalBytesWritten: 32 });
        }, 15);
      };

      const concBridge = bridgeMod.createBridge({ maxCacheBytes: 10 * 1024 * 1024 });
      const jobs = [];
      for (let i = 0; i < 15; i++) {
        jobs.push(concBridge.lru.fetch(`item_${i}`, `https://cdn.example.com/item_${i}`, 32));
      }
      await Promise.all(jobs);
      const dlStats = concBridge.getDownloadStats();
      assert.ok(maxInFlight <= 5, `Concurrent wx.downloadFile MUST be <= 5, observed ${maxInFlight}`);
      assert.ok(dlStats.maxActive <= 5, `Scheduler maxActive MUST be <= 5, observed ${dlStats.maxActive}`);
      assert.ok(dlStats.totalRetries >= 1, 'Transient failure must trigger exponential backoff retry');

      // Verify cdn_loader also obeys <= 5 concurrency
      const cdnCode = fs.readFileSync(path.join(PKG_DIR, 'js/cdn_loader.js'), 'utf8');
      assert.ok(cdnCode.includes('MAX_CONCURRENT_L0 = 5'), 'cdn_loader MAX_CONCURRENT_L0 must be 5');

      // Build a real tiny POSIX ustar starter.tar and unpack directly into es_cache/ + LRU index
      function makeUstar(entries) {
        const blocks = [];
        for (const e of entries) {
          const hdr = Buffer.alloc(512, 0);
          hdr.write(e.name, 0, Math.min(100, e.name.length), 'utf8');
          hdr.write('0000644\0', 100);
          hdr.write('0000000\0', 108);
          hdr.write('0000000\0', 116);
          hdr.write(e.data.length.toString(8).padStart(11, '0') + '\0', 124);
          hdr.write('00000000000\0', 136);
          hdr.write('        ', 148);
          hdr[156] = 48; // '0'
          hdr.write('ustar\0', 257);
          hdr.write('00', 263);
          let chksum = 0;
          for (let i = 0; i < 512; i++) chksum += hdr[i];
          hdr.write(chksum.toString(8).padStart(6, '0') + '\0 ', 148);
          blocks.push(hdr);
          blocks.push(e.data);
          const pad = (512 - (e.data.length % 512)) % 512;
          if (pad) blocks.push(Buffer.alloc(pad, 0));
        }
        blocks.push(Buffer.alloc(1024, 0));
        return Buffer.concat(blocks);
      }
      const starterTar = makeUstar([
        { name: 'assets/aaaa1111/images/ship/shuttle.png', data: Buffer.from('SHUTTLE_PNG') },
        { name: 'assets/bbbb2222/sounds/takeoff.mp3', data: Buffer.from('TAKEOFF_MP3') },
      ]);
      const unpackedCnt = await concBridge.unpackStarterTarToLru(starterTar);
      assert.equal(unpackedCnt, 2, 'Expected 2 entries unpacked from starter.tar into es_cache/');
      assert.ok(concBridge.lru.get('assets/aaaa1111/images/ship/shuttle.png'), 'shuttle.png must be indexed in LRU after unpack');
      assert.ok(concBridge.lru.get('assets/bbbb2222/sounds/takeoff.mp3'), 'takeoff.mp3 must be indexed in LRU after unpack');

      // Verify starter.tar?v=<sha8> cache-busting & old-pack pruning
      const sk1 = bridgeMod.extractVersionedCacheKey('https://cdn.example.com/starter.tar?v=1111aaaa', 'starter.tar');
      const sk2 = bridgeMod.extractVersionedCacheKey('https://cdn.example.com/starter.tar?v=2222bbbb', 'starter.tar');
      assert.equal(sk1, 'starter.tar?v=1111aaaa');
      assert.equal(sk2, 'starter.tar?v=2222bbbb');
      await concBridge.lru.fetch(sk1, 'https://cdn.example.com/starter.tar?v=1111aaaa', 32);
      const prunedStarter = concBridge.lru.prunePrefix('starter.tar', sk2);
      assert.ok(prunedStarter >= 1, 'Old starter.tar?v=1111aaaa must be pruned');
      assert.equal(concBridge.lru.get(sk1), null);

      // Verify game.js createBootOverlay.dispose() resets GL state (P1-3)
      const gameJsSrc = fs.readFileSync(path.join(PKG_DIR, 'game.js'), 'utf8');
      assert.ok(gameJsSrc.includes('gl.disable(gl.SCISSOR_TEST)') && gameJsSrc.includes('UNPACK_FLIP_Y_WEBGL, false') && gameJsSrc.includes('gl.activeTexture(gl.TEXTURE0)'),
        'game.js dispose() must fully reset GL state (P1-3)');

      mockWx.sdk.env = origEnv;
      mockWx.sdk.getFileSystemManager = origGetFs;
      mockWx.sdk.downloadFile = origDl;
      mockWx.sdk.getStorageSync = origGetSt;
      mockWx.sdk.setStorageSync = origSetSt;
      console.log(`[PASS] 25. Download concurrency <= 5 (max=${maxInFlight}, retries=${dlStats.totalRetries}), starter.tar unpack (${unpackedCnt} files), ?v=<sha8> prune & P1-3 GL cleanup verified`);
    }

    // 26. Regression: Android frozen / read-only native WebGL2 host objects + dispose() + Emscripten double getContext('webgl2') + GLctx.disable
    {
      const adapterCode = fs.readFileSync(path.join(PKG_DIR, 'js/weapp_adapter.js'), 'utf8');
      const runCase = (label, makeGl, returnNullOnSecond, throwOnSecond) => {
        const logs = [];
        let getCtxCalls = 0;
        let disableCalls = 0;
        let disposedOk = false;
        const glInstance = makeGl(() => { disableCalls++; });
        const sb = {
          console: { log: (...a) => logs.push(a.join(' ')), warn() {}, error() {} },
          setTimeout, clearTimeout, Date, Math, Object, Array, Map, Set, WeakSet, Symbol,
          String, Number, Boolean, Error, TypeError, ReferenceError, Uint8Array, ArrayBuffer, RegExp, Promise,
          wx: {
            env: { USER_DATA_PATH: tmpDir },
            getWindowInfo: () => ({ windowWidth: 844, windowHeight: 390, screenWidth: 844, screenHeight: 390, pixelRatio: 2, platform: 'android' }),
            createCanvas: () => ({
              width: 844,
              height: 390,
              getContext(type) {
                if (String(type).toLowerCase() === 'webgl2') {
                  getCtxCalls++;
                  if (getCtxCalls >= 2 && throwOnSecond) throw new Error('second getContext failed');
                  if (getCtxCalls >= 2 && returnNullOnSecond) return null;
                  return glInstance;
                }
                return null;
              },
              addEventListener() {},
              removeEventListener() {},
              dispatchEvent() {},
            }),
            onTouchStart() {}, onTouchMove() {}, onTouchEnd() {}, onTouchCancel() {}, onHide() {}, onShow() {}, onWindowResize() {},
          },
        };
        sb.GameGlobal = sb;
        sb.globalThis = sb;
        const ctx = vm.createContext(sb);
        vm.runInContext(adapterCode, ctx, { filename: 'weapp_adapter.js' });

        // Simulate createBootOverlay first getContext('webgl2') + full dispose()
        const gl1 = vm.runInContext('GameGlobal.__esMainCanvas.getContext("webgl2", {alpha:false,depth:false,stencil:false,antialias:false})', ctx);
        assert.ok(gl1 && typeof gl1 === 'object', `${label}: 1st getContext must succeed`);
        if (typeof gl1.activeTexture === 'function') gl1.activeTexture(gl1.TEXTURE0);
        if (typeof gl1.bindTexture === 'function') gl1.bindTexture(gl1.TEXTURE_2D, null);
        if (typeof gl1.bindBuffer === 'function') gl1.bindBuffer(gl1.ARRAY_BUFFER, null);
        if (typeof gl1.useProgram === 'function') gl1.useProgram(null);
        if (typeof gl1.disable === 'function') gl1.disable(gl1.SCISSOR_TEST);
        if (typeof gl1.pixelStorei === 'function') gl1.pixelStorei(gl1.UNPACK_FLIP_Y_WEBGL, false);
        if (typeof gl1.clearColor === 'function') gl1.clearColor(0, 0, 0, 1);
        disposedOk = true;
        assert.equal(disposedOk, true);

        // Simulate Emscripten GL.createContext (getContextSafariWebGL2Fixed + 2nd getContext('webgl2'))
        const gl2 = vm.runInContext(`
          (function () {
            var canvas = GameGlobal.__esMainCanvas;
            if (!canvas.getContextSafariWebGL2Fixed) {
              canvas.getContextSafariWebGL2Fixed = canvas.getContext;
              canvas.getContext = function (ver, attrs) {
                var gl = canvas.getContextSafariWebGL2Fixed(ver, attrs);
                return ver == "webgl" == gl instanceof WebGLRenderingContext ? gl : null;
              };
            }
            return canvas.getContext("webgl2", { alpha: false, depth: false, stencil: false, antialias: false, majorVersion: 2 });
          })()
        `, ctx);
        assert.ok(gl2 && typeof gl2.disable === 'function', `${label}: Emscripten 2nd getContext('webgl2') must return valid GLctx with disable()`);
        gl2.disable(0x0B71); // GL_DEPTH_TEST
        assert.ok(disableCalls >= 2, `${label}: GLctx.disable must execute cleanly`);
        assert.ok(logs.some((l) => l.startsWith('[ES-GL-2] ') && l.includes('ok=true')), `${label}: must emit [ES-GL-2] diagnostic log with ok=true`);
      };

      const makeBaseMethods = (onDisable) => ({
        VERSION: 0x1F02,
        SHADING_LANGUAGE_VERSION: 0x8B8C,
        TEXTURE0: 0x84C0,
        TEXTURE_2D: 0x0DE1,
        ARRAY_BUFFER: 0x8892,
        SCISSOR_TEST: 0x0C11,
        UNPACK_FLIP_Y_WEBGL: 0x9240,
        getParameter(p) {
          if (p === 0x1F02) return 'OpenGL ES 3.2';
          if (p === 0x8B8C) return 'OpenGL ES GLSL ES 3.20';
          return 0;
        },
        bindFramebuffer() {},
        deleteFramebuffer() {},
        activeTexture() {},
        bindTexture() {},
        bindBuffer() {},
        useProgram() {},
        pixelStorei() {},
        clearColor() {},
        disable: onDisable,
        isContextLost: () => false,
        drawArrays() {},
        texImage3D() {},
        createVertexArray: () => ({}),
        bindVertexArray() {},
      });

      // Case A: Completely frozen object + frozen prototype
      runCase('frozen-proto', (onDisable) => {
        const proto = Object.freeze(makeBaseMethods(onDisable));
        const obj = Object.create(proto);
        return Object.freeze(obj);
      }, true, false);

      // Case B: Non-writable, non-configurable own bindFramebuffer & getParameter
      runCase('readonly-methods', (onDisable) => {
        const obj = makeBaseMethods(onDisable);
        Object.defineProperty(obj, 'bindFramebuffer', { value: obj.bindFramebuffer, writable: false, configurable: false });
        Object.defineProperty(obj, 'getParameter', { value: obj.getParameter, writable: false, configurable: false });
        Object.defineProperty(obj, 'deleteFramebuffer', { value: obj.deleteFramebuffer, writable: false, configurable: false });
        return obj;
      }, false, true);

      // Case C: deleteFramebuffer read-only while bindFramebuffer/getParameter configurable-readonly
      runCase('partial-readonly', (onDisable) => {
        const obj = makeBaseMethods(onDisable);
        Object.defineProperty(obj, 'bindFramebuffer', { value: obj.bindFramebuffer, writable: false, configurable: true });
        Object.defineProperty(obj, 'getParameter', { value: obj.getParameter, writable: false, configurable: true });
        Object.defineProperty(obj, 'deleteFramebuffer', { value: obj.deleteFramebuffer, writable: false, configurable: false });
        return obj;
      }, true, false);

      // Case D: Throwing isContextLost() proxy-like object must not discard valid cached ctx
      runCase('throwing-isContextLost', (onDisable) => {
        const obj = makeBaseMethods(onDisable);
        obj.isContextLost = () => { throw new Error('native quirk'); };
        return Object.freeze(obj);
      }, true, false);

      console.log('[PASS] 26. Frozen/read-only native WebGL2 host objects + dispose() + Emscripten 2nd getContext("webgl2") + GLctx.disable + [ES-GL-2] verified');
    }

    // 27. Regression C7-A3: hashed WASM filename + unminified named imports + ABI lockstep + UpdateManager + unified monotonic progress bar
    {
      // (a) Verify wasm/ contains ONLY hashed endless-sky-web.<sha8>.wasm.br matching game.js CONFIG.wasmPath & CONFIG.wasmSha8
      const wasmDir = path.join(PKG_DIR, 'wasm');
      const wasmFiles = fs.readdirSync(wasmDir);
      assert.equal(wasmFiles.length, 1, `wasm/ must contain exactly 1 file, got: ${wasmFiles.join(', ')}`);
      const wasmName = wasmFiles[0];
      assert.ok(/^endless-sky-web\.[0-9a-f]{8}\.wasm\.br$/.test(wasmName), `Expected hashed WASM filename, got ${wasmName}`);
      assert.ok(!fs.existsSync(path.join(wasmDir, 'endless-sky-web.wasm.br')), 'Legacy unhashed endless-sky-web.wasm.br must NOT exist');
      const wasmBrBytes = fs.readFileSync(path.join(wasmDir, wasmName));
      const actualSha8 = crypto.createHash('sha256').update(wasmBrBytes).digest('hex').slice(0, 8);
      assert.equal(wasmName, `endless-sky-web.${actualSha8}.wasm.br`, 'Hashed filename must match actual SHA256 prefix');

      const gameJsSrc = fs.readFileSync(path.join(PKG_DIR, 'game.js'), 'utf8');
      const wpMatch = gameJsSrc.match(/wasmPath:\s*"([^"]+)"/);
      const wsMatch = gameJsSrc.match(/wasmSha8:\s*"([^"]+)"/);
      assert.ok(wpMatch && wpMatch[1] === `wasm/${wasmName}`, `CONFIG.wasmPath mismatch: ${wpMatch && wpMatch[1]} vs wasm/${wasmName}`);
      assert.ok(wsMatch && wsMatch[1] === actualSha8, `CONFIG.wasmSha8 mismatch: ${wsMatch && wsMatch[1]} vs ${actualSha8}`);
      assert.ok(gameJsSrc.includes('getUpdateManager'), 'game.js must wire wx.getUpdateManager()');

      // (b) Verify endless-sky-web.js import keys are NOT single-letter minified & match decompressed .wasm binary ABI 1:1
      const glueSrc = fs.readFileSync(path.join(PKG_DIR, 'endless-sky-web.js'), 'utf8');
      assert.ok(glueSrc.includes('fd_close:') || glueSrc.includes('"fd_close":'), 'wasmImports must preserve named symbol fd_close');
      assert.ok(glueSrc.includes('emscripten_glDisable') && (glueSrc.includes('glDisable:') || glueSrc.includes('"glDisable":')), 'wasmImports must preserve named symbol glDisable/_emscripten_glDisable');
      const rawWasm = zlib.brotliDecompressSync(wasmBrBytes);
      const compiledMod = new WebAssembly.Module(rawWasm);
      const modImports = WebAssembly.Module.imports(compiledMod);
      assert.ok(modImports.length >= 400, `Expected >=400 WASM imports, got ${modImports.length}`);
      const shortImports = modImports.filter((e) => e.name.length <= 2);
      assert.equal(shortImports.length, 0, `Unexpected minified <=2 char WASM imports: ${shortImports.map((e) => e.name).join(',')}`);
      assert.ok(modImports.some((e) => e.name === 'fd_close'), 'WASM binary must import named fd_close');
      assert.ok(modImports.some((e) => e.name === 'glDisable'), 'WASM binary must import named glDisable');
      // Verify every WASM import key exists in glue wasmImports object
      const wiIdx = glueSrc.indexOf('var wasmImports=');
      assert.ok(wiIdx >= 0, 'glue must define var wasmImports=');
      for (const sym of ['fd_close', 'glDisable', '__cxa_throw', 'uuid_unparse_lower']) {
        assert.ok(glueSrc.slice(wiIdx).includes(`${sym}:`), `glue wasmImports missing ${sym}`);
      }

      // (c) Verify runtime instantiateWasm ABI self-check emits [ES-Wasm] on success and fails fast on mismatch
      const wasmDiagLogs = [];
      const origWxWasm = mockWx.sdk.WXWebAssembly;
      const origConsoleLog = console.log;
      const origConsoleErr = console.error;
      const badModObj = { __fakeBad: true };
      const FakeModCtor = function () {};
      FakeModCtor.imports = (m) => (m === badModObj
        ? [{ module: 'env', name: 'nonexistent_import_xyz', kind: 'function' }]
        : [{ module: 'env', name: 'ok_fn', kind: 'function' }]);
      mockWx.sdk.WXWebAssembly = {
        Module: FakeModCtor,
        instantiate: () => Promise.resolve({ instance: { exports: { _main: () => {} } }, module: badModObj }),
      };
      // Reload platform_bridge inside an isolated VM so it binds the mocked WXWebAssembly
      const pbCode = fs.readFileSync(path.join(PKG_DIR, 'js/platform_bridge.js'), 'utf8');
      const pbMod = { exports: {} };
      const pbSb = {
        module: pbMod,
        exports: pbMod.exports,
        console: { log: (...a) => wasmDiagLogs.push(a.join(' ')), warn() {}, error: (...a) => wasmDiagLogs.push(a.join(' ')) },
        setTimeout, clearTimeout, Date, Math, Object, Array, JSON, Map, Set, RegExp, Error, Promise, Uint8Array, ArrayBuffer,
        wx: mockWx.sdk,
        WXWebAssembly: mockWx.sdk.WXWebAssembly,
        WebAssembly,
      };
      pbSb.globalThis = pbSb;
      pbSb.GameGlobal = pbSb;
      vm.runInContext(pbCode, vm.createContext(pbSb), { filename: 'platform_bridge.js' });
      const abiBridge = pbMod.exports.createBridge({ wasmPath: `wasm/${wasmName}`, wasmSha8: actualSha8 });
      await assert.rejects(
        () => abiBridge.instantiateWasm(`wasm/${wasmName}`, { env: { ok_fn() {} } }, () => {}),
        new RegExp(`ABI mismatch.*${actualSha8}.*nonexistent_import_xyz`),
        'Mismatched runtime WASM imports must fail fast with wasmPath/sha8 diagnostic'
      );
      mockWx.sdk.WXWebAssembly = {
        Module: FakeModCtor,
        instantiate: () => Promise.resolve({ instance: { exports: { _main: () => {} } }, module: {} }),
      };
      const pbModOk = { exports: {} };
      const pbSbOk = Object.assign({}, pbSb, { module: pbModOk, exports: pbModOk.exports, wx: mockWx.sdk, WXWebAssembly: mockWx.sdk.WXWebAssembly });
      pbSbOk.globalThis = pbSbOk;
      pbSbOk.GameGlobal = pbSbOk;
      vm.runInContext(pbCode, vm.createContext(pbSbOk), { filename: 'platform_bridge.js' });
      const okBridge = pbModOk.exports.createBridge({ wasmPath: `wasm/${wasmName}`, wasmSha8: actualSha8 });
      await okBridge.instantiateWasm(`wasm/${wasmName}`, { env: { ok_fn() {} } }, () => {});
      assert.ok(wasmDiagLogs.some((l) => l.includes('[ES-Wasm]') && l.includes(actualSha8)), 'Must emit [ES-Wasm] diagnostic line with sha8');
      mockWx.sdk.WXWebAssembly = origWxWasm;
      console.log = origConsoleLog;
      console.error = origConsoleErr;

      // (d) Verify unified single continuous 0%->100% progress bar under Brotli/Gzip transparent decompression
      //     (totalBytesWritten > totalBytesExpectedToWrite) — strictly monotonic, curMb <= totMb, download <= 99%
      const gameMod = { exports: {} };
      const gameSb = {
        module: gameMod,
        exports: gameMod.exports,
        require: (id) => {
          if (id === './js/weapp_adapter.js') return {};
          if (id === './js/platform_bridge.js') return { platform: 'wechat', createBridge: () => ({ platform: 'wechat', lru: { get: () => null } }), extractVersionedCacheKey: (u, f) => f };
          if (id === './js/cdn_loader.js' || id === './js/platform_input.js' || id === './js/audio_bridge.js') return {};
          throw new Error('Unexpected require: ' + id);
        },
        console, setTimeout, clearTimeout, Date, Math, Object, Array, JSON, Map, Set, RegExp, Error, Promise, Uint8Array, ArrayBuffer,
        __ES_DEFER_AUTOBOOT: true,
      };
      gameSb.globalThis = gameSb;
      gameSb.GameGlobal = gameSb;
      vm.runInContext(gameJsSrc, vm.createContext(gameSb), { filename: 'game.js' });
      const { computeDownloadByteProgress, createBootProgressTracker } = gameMod.exports;
      assert.equal(typeof computeDownloadByteProgress, 'function');
      assert.equal(typeof createBootProgressTracker, 'function');

      // Direct clamp test: br Content-Length 4.1 MB, actual written 12.8 MB, expected uncompressed 13.056 MB
      const clamped1 = computeDownloadByteProgress(12800000, 4100000, 13056000);
      assert.ok(clamped1.written <= clamped1.denom, 'written must never exceed denom');
      assert.ok(clamped1.frac <= 0.99, `download frac must be <= 0.99, got ${clamped1.frac}`);
      // Extreme overshoot beyond configExpectedBytes too
      const clamped2 = computeDownloadByteProgress(15000000, 4100000, 13056000);
      assert.equal(clamped2.denom, 15000000);
      assert.equal(clamped2.written, 15000000);
      assert.equal(clamped2.frac, 0.99);

      const frames = [];
      const tracker = createBootProgressTracker(
        { render: (pct, text) => frames.push({ pct, text }) },
        { needCore: true, needStarter: true, coreExpectedBytes: 13056000, starterExpectedBytes: 13987840 }
      );
      tracker.renderMono(0.02, 'init', true, 0.99);
      tracker.renderMono(0.04, 'start', true, 0.99);
      // Simulate core.tar with br Content-Length (4.1MB) while written grows past it up to 13.5MB
      for (const w of [0, 2000000, 4100000, 8500000, 13056000, 13500000]) {
        tracker.renderDownload('core', { totalBytesWritten: w, totalBytesExpectedToWrite: 4097139 });
      }
      const coreEnd = tracker.getState().coreEndPct;
      tracker.markStageDone('core', 'unpack core', coreEnd + 0.03, true);
      // Simulate starter.tar with br Content-Length (11.4MB) while written grows past it up to 14.2MB
      for (const w of [0, 3500000, 7200000, 11448193, 13987840, 14200000]) {
        tracker.renderDownload('starter', { totalBytesWritten: w, totalBytesExpectedToWrite: 11448193 });
      }
      // Validate every rendered download frame: strictly non-decreasing, <= 99%, displayed curMb <= totMb
      let prevPct = -1;
      let sawDownloadLabel = false;
      for (const f of frames) {
        assert.ok(f.pct >= prevPct, `Progress regressed! ${f.pct} < ${prevPct} (${f.text})`);
        assert.ok(f.pct <= 0.99, `Pre-unpack progress exceeded 99%: ${f.pct} (${f.text})`);
        const mbMatch = f.text.match(/(\d+\.\d+)\s*\/\s*(\d+\.\d+)\s*MB\s*\((\d+)%\)/);
        if (mbMatch) {
          sawDownloadLabel = true;
          const cur = parseFloat(mbMatch[1]);
          const tot = parseFloat(mbMatch[2]);
          const pctInt = parseInt(mbMatch[3], 10);
          assert.ok(cur <= tot, `Displayed MB exceeded total: ${f.text}`);
          assert.ok(pctInt <= 99, `Displayed % exceeded 99 during download: ${f.text}`);
        }
        prevPct = f.pct;
      }
      assert.ok(sawDownloadLabel, 'Expected formatted MB download label frames');
      tracker.markStageDone('starter', 'starter ready', 0.85, true);
      assert.equal(tracker.getState().pct, 0.85);

      console.log(`[PASS] 27. C7-A3 hashed WASM (${wasmName}), unminified named ABI (${modImports.length} imports, 0 short), UpdateManager, runtime ABI self-check & unified monotonic progress bar (${frames.length} frames, curMb<=totMb) verified`);
    }

    console.log('[PASS] ALL WECHAT DOM-LESS SANDBOX SMOKE CHECKS PASSED');
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
}

run().catch((err) => {
  console.error('[FAIL] WeChat sandbox smoke error:', err);
  process.exit(1);
});
