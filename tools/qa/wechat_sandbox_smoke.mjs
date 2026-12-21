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
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import { createRequire } from 'node:module';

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
    const flushed = gameMod.api.flushSaves(memfs);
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

    // 9. Verify intel_guides.txt unpacked at root /intel_guides.txt (not /data/_ui/)
    if (memfs._files.has('/intel_guides.txt')) {
      assert.ok(!memfs._files.has('/data/_ui/intel_guides.txt'), 'intel_guides.txt must NOT be in /data/_ui/');
      console.log('[PASS] 9. intel_guides.txt placed at /intel_guides.txt (outside /data/_ui/)');
    } else {
      console.log('[INFO] 9. core.tar not yet rebuilt with /intel_guides.txt (will verify after bundle rebuild)');
    }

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
    const fbCount = gameMod.api.flushSaves();
    assert.ok(fbCount >= 1, `Expected flushSaves() with no arg to fall back to Module.FS and write >=1 file, got ${fbCount}`);
    const hydratedFb = createMockMemfs();
    gameMod.api.hydrateSaves(hydratedFb);
    assert.equal(hydratedFb.readFile('/saves/fallback_save.txt', { encoding: 'utf8' }), 'pilot "兜底"\n');
    sandbox.Module.FS = origModuleFs;
    console.log(`[PASS] 11. flushSaves() Module.FS fallback persisted USER_DATA_PATH/saves (flushed=${fbCount})`);

    // 12. Verify malformed ?invite=%ZZ does not throw URIError, and duplicate onShow invite fires once
    const inviteCalls = [];
    const origCcall2 = sandbox.Module.ccall;
    sandbox.Module._esOnShareInviteReceived = () => {};
    sandbox.Module.ccall = (fnName, ret, types, args) => {
      if (fnName === 'esOnShareInviteReceived') inviteCalls.push(args[0]);
      return origCcall2(fnName, ret, types, args);
    };
    const origLocation = sandbox.location;
    sandbox.location = { search: '?invite=%ZZ', href: 'https://minigame.local/?invite=%ZZ' };
    const inviteBridge = bridgeMod.createBridge({ maxCacheBytes: 2500 });
    assert.ok(inviteBridge && typeof inviteBridge.flushSaves === 'function', 'Malformed ?invite=%ZZ must not break bridge creation');
    assert.equal(inviteCalls.length, 0, 'Malformed ?invite=%ZZ must be ignored');
    sandbox.location = origLocation;
    sandbox.__esReceiveShareInvite('VALID_TOK_123');
    sandbox.__esReceiveShareInvite('VALID_TOK_123');
    assert.equal(inviteCalls.length, 1, `Duplicate invite token must trigger exactly 1 callback, got ${inviteCalls.length}`);
    assert.equal(inviteCalls[0], 'VALID_TOK_123');
    sandbox.Module.ccall = origCcall2;
    delete sandbox.Module._esOnShareInviteReceived;
    console.log('[PASS] 12. ?invite=%ZZ safe ignore & duplicate invite deduplication verified');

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

    // 14. Verify renderDrillPoster (750x600) + saveDrillPoster permission-denied fallback
    const drawnTexts = [];
    let savedAlbumArgs = null;
    const mockCtx = {
      fillStyle: '',
      strokeStyle: '',
      lineWidth: 1,
      font: '',
      textAlign: '',
      textBaseline: '',
      createLinearGradient: () => ({ addColorStop() {} }),
      createRadialGradient: () => ({ addColorStop() {} }),
      fillRect() {},
      beginPath() {},
      moveTo() {},
      lineTo() {},
      closePath() {},
      arc() {},
      fill() {},
      stroke() {},
      fillText(t) { drawnTexts.push(String(t)); },
    };
    const origOffscreen = mockWx.sdk.createOffscreenCanvas;
    const origSaveAlbum = mockWx.sdk.saveImageToPhotosAlbum;
    mockWx.sdk.createOffscreenCanvas = ({ width, height }) => {
      assert.equal(width, 750, 'Poster width must be 750');
      assert.equal(height, 600, 'Poster height must be 600');
      return {
        width,
        height,
        getContext: () => mockCtx,
        toTempFilePathSync: () => 'wxfile://tmp/drill_poster_750x600.png',
      };
    };
    mockWx.sdk.saveImageToPhotosAlbum = (opts) => {
      savedAlbumArgs = opts;
      if (opts && typeof opts.fail === 'function') opts.fail({ errMsg: 'saveImageToPhotosAlbum:fail auth deny' });
    };
    const posterUrl = gameMod.api.renderDrillPoster({
      captainName: '陆星辞',
      shipName: '红隼',
      swizzle: 5,
      swizzleName: '商盟钴蓝',
      timeText: '00:48.6',
      defeated: 4,
      total: 4,
      victory: true,
      deltaText: '首战清剿纪录已归档',
    });
    assert.equal(posterUrl, 'wxfile://tmp/drill_poster_750x600.png', 'renderDrillPoster must return WeChat tempFilePath');
    assert.ok(drawnTexts.some((t) => t.includes('沧茫星穹')), 'Poster must draw title 《沧茫星穹》');
    assert.ok(drawnTexts.some((t) => t.includes('商盟钴蓝')), 'Poster must draw Chinese swizzle name');
    assert.ok(drawnTexts.some((t) => t.includes('00:48.6')), 'Poster must draw formatted drill time');
    let saveOutcome = null;
    gameMod.api.saveDrillPoster({ captainName: '陆星辞', shipName: '红隼', swizzle: 5, swizzleName: '商盟钴蓝', timeText: '00:48.6', defeated: 4, total: 4, victory: true }, (ok, msg) => {
      saveOutcome = { ok, msg };
    });
    assert.ok(savedAlbumArgs && savedAlbumArgs.filePath === 'wxfile://tmp/drill_poster_750x600.png', 'saveDrillPoster must invoke wx.saveImageToPhotosAlbum');
    assert.equal(saveOutcome.ok, false, 'Permission deny must report ok=false');
    assert.ok(saveOutcome.msg.includes('相册权限'), `Expected album permission hint, got: ${saveOutcome.msg}`);
    mockWx.sdk.createOffscreenCanvas = origOffscreen;
    mockWx.sdk.saveImageToPhotosAlbum = origSaveAlbum;
    console.log('[PASS] 14. renderDrillPoster (750x600) & saveDrillPoster album permission-deny fallback verified');

    // 15. Verify production wechat_release constraints if directory exists alongside PKG_DIR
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
      console.log(`[PASS] 15. wechat_release assertions verified (${relTotal} B <= 2 MB, urlCheck=true, zero example.com)`);
    } else {
      console.log('[INFO] 15. wechat_release not yet built (will verify after build_prod_release.py)');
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
