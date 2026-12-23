/**
 * Zero-thread CDN streaming audio bridge for Web (AudioContext + HTMLAudioElement)
 * and WeChat/Douyin Minigames (InnerAudioContext pool).
 * Reads "sounds" mapping from asset_index.json and exposes window.__esAudioBridge & window.__esAudioStats.
 */
(function (global) {
  'use strict';

  var stats = {
    bgmRequests: 0,
    sfxRequests: 0,
    sfxPlayed: 0,
    loopStarts: 0,
    activeLoops: 0,
    errors: 0
  };
  global.__esAudioStats = stats;

  var soundMap = null;
  var soundMapLoading = false;
  var lastSfxTime = Object.create(null);
  var SFX_THROTTLE_MS = 25;

  var masterVol = 1.0;
  var musicVol = 1.0;
  var sfxVol = 1.0;
  var isPaused = false;
  var loopsPaused = false;

  // Web Audio state
  var audioCtx = null;
  var sfxBufferCache = Object.create(null);
  var sfxBufferOrder = [];
  var sfxBufferBytes = 0;
  var SFX_BUFFER_CACHE_MAX_BYTES = 16 * 1024 * 1024; // 16 MB cap to prevent iOS Jetsam
  var sfxFetching = Object.create(null);
  var sfxWaiters = Object.create(null);
  var activeLoops = Object.create(null);
  var bgmEl = null;
  var currentBgmName = '';
  var pendingBgm = null;
  var bgmRequestId = 0;
  var audioInterrupted = false;
  var unlockBound = false;
  var coreSoundsPrewarmed = false;
  var forceInnerAudio = false;
  var audioUnlocked = false;
  var decodedCount = 0;
  var audioErrCount = 0;
  var audioMode = 'none'; // 'webaudio' | 'inner' | 'none'
  var bootDiagLogged = false;
  var firstPlayDiagLogged = false;
  var innerAudioOptionSet = false;
  var CORE_PREWARM_SOUNDS = [
    'ui/click',
    'ui/click soft',
    'ui/buzz soft',
    'takeoff',
    'landing',
    'hyperdrive',
    'ion tiny',
    'ion small',
    'plasma tiny',
    'plasma small',
    'atomic tiny',
    'blaster',
    'laser',
    'explosion tiny',
    'explosion small'
  ];

  // Minigame InnerAudioContext pool
  var MINIGAME_SFX_POOL_MAX = 6;
  var minigameSfxPool = [];
  var minigameSfxIdx = 0;
  var minigameBgm = null;
  var minigameBgmUrl = '';

  function updateActiveLoopStat() {
    stats.activeLoops = Object.keys(activeLoops).length;
  }

  function flushPendingBgm() {
    if (!pendingBgm || !soundMap) return;
    var p = pendingBgm;
    pendingBgm = null;
    bridge.playMusic(p.name, p.vol);
  }

  function getMinigameSdk() {
    if (typeof wx !== 'undefined' && wx && typeof wx.createInnerAudioContext === 'function') return wx;
    if (typeof tt !== 'undefined' && tt && typeof tt.createInnerAudioContext === 'function') return tt;
    return null;
  }

  function applyMinigameAudioOptions(sdk) {
    if (innerAudioOptionSet || !sdk) return;
    innerAudioOptionSet = true;
    if (typeof sdk.setInnerAudioOption === 'function') {
      try {
        sdk.setInnerAudioOption({ obeyMuteSwitch: false, mixWithOther: true });
      } catch (_) {}
    }
  }

  function currentAudioMode() {
    var sdk = getMinigameSdk();
    if (forceInnerAudio) return sdk ? 'inner' : 'none';
    if (audioCtx) return 'webaudio';
    if (sdk) return (typeof sdk.createWebAudioContext === 'function') ? 'webaudio' : 'inner';
    var Ctx = global.AudioContext || global.webkitAudioContext;
    return Ctx ? 'webaudio' : 'none';
  }

  function logAudioDiag(tag) {
    audioMode = currentAudioMode();
    var state = (audioCtx && audioCtx.state) ? String(audioCtx.state) : (audioMode === 'inner' ? 'running' : 'suspended');
    var diag = {
      tag: tag,
      mode: audioMode,
      state: state,
      unlocked: audioUnlocked,
      decoded: decodedCount,
      err: audioErrCount
    };
    global.__esAudioDiag = diag;
    if (typeof console !== 'undefined' && console.log) {
      console.log(
        '[ES-Audio] mode=' + diag.mode
        + ' state=' + diag.state
        + ' unlocked=' + diag.unlocked
        + ' decoded=' + diag.decoded
        + ' err=' + diag.err
      );
    }
    return diag;
  }

  function recordAudioError() {
    stats.errors += 1;
    audioErrCount += 1;
  }

  function toStandaloneArrayBuffer(raw) {
    if (!raw) return null;
    if (Object.prototype.toString.call(raw) === '[object ArrayBuffer]') {
      return (typeof raw.slice === 'function') ? raw.slice(0) : raw;
    }
    if (typeof ArrayBuffer !== 'undefined' && ArrayBuffer.isView && ArrayBuffer.isView(raw)) {
      return raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength);
    }
    var u8 = raw instanceof Uint8Array ? raw : new Uint8Array(raw);
    return u8.buffer.slice(u8.byteOffset, u8.byteOffset + u8.byteLength);
  }

  function decodeAudioCompat(ctx, rawBuf) {
    return new Promise(function (resolve, reject) {
      var ab = toStandaloneArrayBuffer(rawBuf);
      if (!ctx || typeof ctx.decodeAudioData !== 'function' || !ab) {
        reject(new Error('decodeAudioData unavailable'));
        return;
      }
      var settled = false;
      var finishOk = function (decoded) {
        if (settled) return;
        settled = true;
        if (!decoded) {
          reject(new Error('decodeAudioData returned empty buffer'));
          return;
        }
        resolve(decoded);
      };
      var finishErr = function (err) {
        if (settled) return;
        settled = true;
        reject(err || new Error('decodeAudioData failed'));
      };
      try {
        // Prefer callback signature for Android WeChat compatibility while also handling Promise-only engines.
        var ret = ctx.decodeAudioData(ab, finishOk, finishErr);
        if (ret && typeof ret.then === 'function') {
          ret.then(finishOk, finishErr);
        }
      } catch (err) {
        finishErr(err);
      }
    });
  }

  function resolveCdnUrl(relUrl) {
    if (!relUrl) return '';
    if (global.__esCdnLoader && typeof global.__esCdnLoader.resolveUrl === 'function') {
      return global.__esCdnLoader.resolveUrl(relUrl);
    }
    var base = (typeof global.__ES_CDN_BASE_URL === 'string') ? global.__ES_CDN_BASE_URL.replace(/\/+$/, '') : '';
    var encoded = relUrl.replace(/^\/+/, '').split('/').map(encodeURIComponent).join('/');
    return base ? (base + '/' + encoded) : encoded;
  }

  function ensureSoundMap() {
    if (soundMap) return soundMap;
    if (global.__esCdnLoader && global.__esCdnLoader.manifest && global.__esCdnLoader.manifest.sounds) {
      soundMap = global.__esCdnLoader.manifest.sounds;
      flushPendingBgm();
      return soundMap;
    }
    if (typeof global.Module !== 'undefined' && global.Module.FS) {
      try {
        var raw = global.Module.FS.readFile('/asset_index.json', { encoding: 'utf8' });
        var parsed = JSON.parse(raw);
        if (parsed && parsed.sounds) {
          soundMap = parsed.sounds;
          flushPendingBgm();
          return soundMap;
        }
      } catch (_) {}
    }
    if (!soundMapLoading && typeof fetch === 'function') {
      soundMapLoading = true;
      var manifestUrl = (typeof global.__ES_ASSET_INDEX_URL === 'string' && global.__ES_ASSET_INDEX_URL)
        ? global.__ES_ASSET_INDEX_URL
        : resolveCdnUrl('asset_index.json');
      fetch(manifestUrl)
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (json) {
          if (json && json.sounds) {
            soundMap = json.sounds;
            flushPendingBgm();
          }
        })
        .catch(function () {})
        .finally(function () { soundMapLoading = false; });
    }
    return null;
  }

  function lookupSoundRel(name) {
    var map = ensureSoundMap();
    if (!map || !name) return '';
    return map[name] || '';
  }

  function lookupSoundUrl(name) {
    var rel = lookupSoundRel(name);
    return rel ? resolveCdnUrl(rel) : '';
  }

  function ensureAudioContext() {
    var sdk = getMinigameSdk();
    if (sdk) applyMinigameAudioOptions(sdk);
    if (forceInnerAudio) return null;
    if (audioCtx) return audioCtx;
    if (sdk && typeof sdk.createWebAudioContext === 'function') {
      try {
        var wctx = sdk.createWebAudioContext();
        if (wctx && typeof wctx.decodeAudioData === 'function') {
          audioCtx = wctx;
          audioMode = 'webaudio';
          return audioCtx;
        }
      } catch (_) {}
      // WebAudioContext unavailable or broken on this Android WeChat build: fall back to InnerAudioContext pool.
      forceInnerAudio = true;
      audioMode = 'inner';
      recordAudioError();
      logAudioDiag('fallback');
      return null;
    }
    if (sdk) {
      forceInnerAudio = true;
      audioMode = 'inner';
      return null;
    }
    var Ctx = global.AudioContext || global.webkitAudioContext;
    if (!Ctx) return null;
    try {
      audioCtx = new Ctx();
      audioMode = 'webaudio';
    } catch (e) {
      recordAudioError();
      return null;
    }
    return audioCtx;
  }

  function needsAudioResume(ctx) {
    return ctx && (ctx.state === 'suspended' || ctx.state === 'interrupted');
  }

  function unlockWebAudio() {
    var sdk = getMinigameSdk();
    if (sdk) applyMinigameAudioOptions(sdk);
    audioUnlocked = true;
    if (audioInterrupted || isPaused) return;
    if (!audioCtx && !forceInnerAudio) {
      ensureAudioContext();
    }
    if (needsAudioResume(audioCtx)) {
      try {
        var rp = audioCtx.resume();
        if (rp && typeof rp.then === 'function') {
          rp.then(function () {
            if (!firstPlayDiagLogged) {
              firstPlayDiagLogged = true;
              logAudioDiag('unlock');
            }
          }, function () {});
        }
      } catch (_) {}
    }
    if (bgmEl && bgmEl.paused && currentBgmName) {
      var p = bgmEl.play();
      if (p && typeof p.catch === 'function') p.catch(function () {});
    }
    if (minigameBgm && currentBgmName && minigameBgmUrl && typeof minigameBgm.play === 'function') {
      try { minigameBgm.play(); } catch (_) {}
    }
    if (!coreSoundsPrewarmed && typeof bridge.prewarmCoreSounds === 'function') {
      coreSoundsPrewarmed = true;
      try { bridge.prewarmCoreSounds(true); } catch (_) {}
    }
    if (!firstPlayDiagLogged) {
      firstPlayDiagLogged = true;
      logAudioDiag('unlock');
    }
  }
  global.__esUnlockAudio = unlockWebAudio;

  function bindAudioUnlockAndInterruption() {
    if (unlockBound) return;
    unlockBound = true;
    var sdk = getMinigameSdk();
    if (sdk) {
      applyMinigameAudioOptions(sdk);
      if (global.__esMainCanvas && typeof global.__esMainCanvas.addEventListener === 'function') {
        try { global.__esMainCanvas.addEventListener('touchstart', unlockWebAudio); } catch (_) {}
      }
      if (typeof sdk.onTouchStart === 'function' && !global.__esMainCanvas) {
        try { sdk.onTouchStart(unlockWebAudio); } catch (_) {}
      }
      if (typeof sdk.onAudioInterruptionBegin === 'function') {
        try {
          sdk.onAudioInterruptionBegin(function () {
            audioInterrupted = true;
            try {
              if (minigameBgm && typeof minigameBgm.pause === 'function') minigameBgm.pause();
            } catch (_) {}
            var keys = Object.keys(activeLoops);
            for (var i = 0; i < keys.length; i++) applyLoopGain(activeLoops[keys[i]]);
          });
        } catch (_) {}
      }
      if (typeof sdk.onAudioInterruptionEnd === 'function') {
        try {
          sdk.onAudioInterruptionEnd(function () {
            audioInterrupted = false;
            if (!isPaused) bridge.resumeAll();
          });
        } catch (_) {}
      }
    } else if (typeof document !== 'undefined') {
      ['pointerdown', 'keydown', 'touchstart'].forEach(function (ev) {
        document.addEventListener(ev, unlockWebAudio, { passive: true, capture: true });
      });
    }
    if (!bootDiagLogged) {
      bootDiagLogged = true;
      logAudioDiag('boot');
    }
  }
  bindAudioUnlockAndInterruption();

  function estimateBufferBytes(decoded) {
    if (!decoded) return 0;
    if (typeof decoded.byteLength === 'number') return decoded.byteLength;
    var ch = decoded.numberOfChannels || 1;
    var len = decoded.length || 0;
    return ch * len * 4;
  }

  function cacheDecodedBuffer(url, decoded) {
    var sz = estimateBufferBytes(decoded);
    if (sfxBufferCache[url]) {
      var prevIdx = sfxBufferOrder.indexOf(url);
      if (prevIdx >= 0) sfxBufferOrder.splice(prevIdx, 1);
      sfxBufferBytes -= estimateBufferBytes(sfxBufferCache[url]);
    }
    sfxBufferCache[url] = decoded;
    sfxBufferOrder.push(url);
    sfxBufferBytes += sz;
    while (sfxBufferBytes > SFX_BUFFER_CACHE_MAX_BYTES && sfxBufferOrder.length > 1) {
      var oldest = sfxBufferOrder.shift();
      if (sfxBufferCache[oldest]) {
        sfxBufferBytes -= estimateBufferBytes(sfxBufferCache[oldest]);
        delete sfxBufferCache[oldest];
      }
    }
    if (sfxBufferBytes < 0) sfxBufferBytes = 0;
  }

  function loadWebAudioBuffer(url, cb, lruKeyOverride, onFallback) {
    var ctx = ensureAudioContext();
    if (!ctx) {
      if (typeof onFallback === 'function') onFallback();
      return;
    }
    if (sfxBufferCache[url]) {
      var hitIdx = sfxBufferOrder.indexOf(url);
      if (hitIdx >= 0) {
        sfxBufferOrder.splice(hitIdx, 1);
        sfxBufferOrder.push(url);
      }
      cb(ctx, sfxBufferCache[url]);
      return;
    }
    if (!sfxWaiters[url]) sfxWaiters[url] = [];
    sfxWaiters[url].push({ cb: cb, onFallback: onFallback });
    if (sfxFetching[url]) return;
    sfxFetching[url] = true;
    var sdk = getMinigameSdk();
    var gBridge = (typeof global.__esMinigameBridge !== 'undefined') ? global.__esMinigameBridge : null;
    var lruKey = lruKeyOverride || url;
    var loadBytesPromise;
    if (sdk && gBridge && gBridge.lru && typeof gBridge.lru.fetch === 'function' && typeof sdk.getFileSystemManager === 'function') {
      loadBytesPromise = gBridge.lru.fetch(lruKey, url).then(function (localPath) {
        var fsm = sdk.getFileSystemManager();
        var readPromise = (typeof fsm.readFile === 'function')
          ? new Promise(function (resolve, reject) {
            fsm.readFile({
              filePath: localPath,
              success: function (res) { resolve(res.data); },
              fail: function (err) {
                if (typeof gBridge.lru.remove === 'function') gBridge.lru.remove(lruKey);
                reject(err);
              }
            });
          })
          : Promise.resolve(fsm.readFileSync(localPath));
        return readPromise.then(function (raw) {
          return toStandaloneArrayBuffer(raw);
        });
      });
    } else {
      loadBytesPromise = fetch(url).then(function (resp) {
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        return resp.arrayBuffer();
      }).then(toStandaloneArrayBuffer);
    }
    loadBytesPromise
      .then(function (arr) {
        return decodeAudioCompat(ctx, arr);
      })
      .then(function (decoded) {
        decodedCount += 1;
        cacheDecodedBuffer(url, decoded);
        var waiters = sfxWaiters[url] || [];
        delete sfxWaiters[url];
        for (var i = 0; i < waiters.length; i++) {
          waiters[i].cb(ctx, decoded);
        }
      })
      .catch(function () {
        recordAudioError();
        var waiters = sfxWaiters[url] || [];
        delete sfxWaiters[url];
        if (sdk && decodedCount === 0 && !forceInnerAudio) {
          // First decodeAudioData failed on minigame: switch cleanly to InnerAudioContext pool.
          forceInnerAudio = true;
          audioMode = 'inner';
          logAudioDiag('decode_fallback');
          for (var j = 0; j < waiters.length; j++) {
            if (typeof waiters[j].onFallback === 'function') waiters[j].onFallback();
          }
        }
      })
      .finally(function () {
        delete sfxFetching[url];
      });
  }

  function clampVol(v) {
    if (typeof v !== 'number' || isNaN(v)) return 0;
    return Math.max(0, Math.min(1, v));
  }

  function resolveMinigameAudioPath(url, lruKey, cb) {
    var gBridge = (typeof global.__esMinigameBridge !== 'undefined') ? global.__esMinigameBridge : null;
    if (lruKey && gBridge && gBridge.lru && typeof gBridge.lru.get === 'function') {
      var cached = gBridge.lru.get(lruKey);
      if (cached) {
        cb(cached);
        return;
      }
    }
    if (lruKey && gBridge && gBridge.lru && typeof gBridge.lru.fetch === 'function') {
      gBridge.lru.fetch(lruKey, url).then(function (localPath) {
        cb(localPath || url);
      }).catch(function () {
        cb(url);
      });
      return;
    }
    cb(url);
  }

  function playWebSfx(url, vol, lruKey) {
    var sdk = getMinigameSdk();
    var ctx = ensureAudioContext();
    if (!ctx) {
      if (sdk) playMinigameSfx(sdk, url, vol, lruKey);
      return;
    }
    if (needsAudioResume(ctx) && !isPaused && !audioInterrupted) {
      try {
        var rp = ctx.resume();
        if (rp && typeof rp.catch === 'function') rp.catch(function () {});
      } catch (_) {}
    }
    loadWebAudioBuffer(url, function (activeCtx, buf) {
      if (!buf || isPaused || audioInterrupted || sfxVol <= 0 || masterVol <= 0) return;
      try {
        var src = activeCtx.createBufferSource();
        var gainNode = activeCtx.createGain();
        src.buffer = buf;
        gainNode.gain.value = clampVol(vol);
        src.connect(gainNode);
        gainNode.connect(activeCtx.destination);
        src.onended = function () {
          try { src.disconnect(); } catch (_) {}
          try { gainNode.disconnect(); } catch (_) {}
        };
        src.start(0);
        stats.sfxPlayed += 1;
        if (!firstPlayDiagLogged) {
          firstPlayDiagLogged = true;
          logAudioDiag('first_sfx');
        }
      } catch (e) {
        recordAudioError();
        if (sdk && decodedCount === 0) {
          forceInnerAudio = true;
          audioMode = 'inner';
          playMinigameSfx(sdk, url, vol, lruKey);
        }
      }
    }, lruKey, sdk ? function () { playMinigameSfx(sdk, url, vol, lruKey); } : null);
  }

  function playMinigameSfx(sdk, url, vol, lruKey) {
    if (!sdk || sfxVol <= 0 || masterVol <= 0) return;
    applyMinigameAudioOptions(sdk);
    resolveMinigameAudioPath(url, lruKey, function (srcPath) {
      if (isPaused || audioInterrupted || sfxVol <= 0 || masterVol <= 0) return;
      try {
        if (minigameSfxPool.length < MINIGAME_SFX_POOL_MAX) {
          var inst = sdk.createInnerAudioContext();
          if (typeof inst.onError === 'function') {
            inst.onError(function () { recordAudioError(); });
          }
          minigameSfxPool.push(inst);
        }
        var player = minigameSfxPool[minigameSfxIdx % minigameSfxPool.length];
        minigameSfxIdx = (minigameSfxIdx + 1) % minigameSfxPool.length;
        try { player.stop(); } catch (_) {}
        player.src = srcPath;
        player.volume = clampVol(vol);
        player.play();
        stats.sfxPlayed += 1;
        if (!firstPlayDiagLogged) {
          firstPlayDiagLogged = true;
          logAudioDiag('first_inner_sfx');
        }
      } catch (e) {
        recordAudioError();
      }
    });
  }

  function fadeAndStopWebLoop(entry) {
    if (!entry || !entry.src || !entry.gainNode || !audioCtx) return;
    try {
      var now = audioCtx.currentTime;
      var g = entry.gainNode.gain;
      g.cancelScheduledValues(now);
      g.setValueAtTime(g.value, now);
      g.linearRampToValueAtTime(0.0, now + 0.08);
      entry.src.stop(now + 0.085);
      setTimeout(function () {
        try { entry.src.disconnect(); } catch (_) {}
        try { entry.gainNode.disconnect(); } catch (_) {}
      }, 120);
    } catch (_) {
      try { entry.src.stop(0); } catch (__) {}
    }
  }

  function applyLoopGain(entry) {
    if (!entry) return;
    var effective = (isPaused || audioInterrupted || loopsPaused || sfxVol <= 0 || masterVol <= 0) ? 0 : clampVol(entry.targetVol);
    if (entry.gainNode && audioCtx) {
      try {
        var now = audioCtx.currentTime;
        entry.gainNode.gain.cancelScheduledValues(now);
        entry.gainNode.gain.setTargetAtTime(effective, now, 0.02);
      } catch (_) {}
    }
    if (entry.minigameCtx) {
      try {
        entry.minigameCtx.volume = effective;
        if (effective <= 0 && typeof entry.minigameCtx.pause === 'function') {
          entry.minigameCtx.pause();
        } else if (effective > 0 && typeof entry.minigameCtx.play === 'function') {
          entry.minigameCtx.play();
        }
      } catch (_) {}
    }
  }

  var bridge = {
    isLoopingSound: function (name) {
      var map = ensureSoundMap();
      if (!map) return -1;
      var rel = map[name];
      if (!rel) return 0;
      return rel.indexOf('~.') !== -1 ? 1 : 0;
    },

    playSfx: function (name, vol) {
      if (isPaused || !name || sfxVol <= 0 || masterVol <= 0) return;
      var now = Date.now();
      if (lastSfxTime[name] && (now - lastSfxTime[name]) < SFX_THROTTLE_MS) return;
      lastSfxTime[name] = now;

      stats.sfxRequests += 1;
      var rel = lookupSoundRel(name);
      if (!rel) return;
      var url = resolveCdnUrl(rel);
      if (!url) return;

      var effVol = (typeof vol === 'number') ? clampVol(vol) : clampVol(masterVol * sfxVol);
      if (effVol < 0.01) return;

      var sdk = getMinigameSdk();
      if (sdk && (forceInnerAudio || typeof sdk.createWebAudioContext !== 'function')) {
        playMinigameSfx(sdk, url, effVol, rel);
      } else {
        playWebSfx(url, effVol, rel);
      }
    },

    unlock: unlockWebAudio,

    getDiag: function () {
      audioMode = currentAudioMode();
      return {
        mode: audioMode,
        state: (audioCtx && audioCtx.state) ? String(audioCtx.state) : (audioMode === 'inner' ? 'running' : 'suspended'),
        unlocked: audioUnlocked,
        decoded: decodedCount,
        err: audioErrCount
      };
    },

    prewarmCoreSounds: function (cachedOnly) {
      var map = ensureSoundMap();
      if (!map) return 0;
      var sdk = getMinigameSdk();
      var gBridge = (typeof global.__esMinigameBridge !== 'undefined') ? global.__esMinigameBridge : null;
      var queued = 0;
      for (var i = 0; i < CORE_PREWARM_SOUNDS.length; i++) {
        var rel = map[CORE_PREWARM_SOUNDS[i]];
        if (!rel) continue;
        if (cachedOnly && sdk && gBridge && gBridge.lru && typeof gBridge.lru.get === 'function') {
          if (!gBridge.lru.get(rel)) continue;
        }
        var url = resolveCdnUrl(rel);
        if (!url || sfxBufferCache[url] || sfxFetching[url]) continue;
        loadWebAudioBuffer(url, function () {}, rel);
        queued += 1;
      }
      return queued;
    },

    startLoop: function (name, vol) {
      if (!name) return;
      var effVol = (typeof vol === 'number') ? clampVol(vol) : clampVol(masterVol * sfxVol);
      if (activeLoops[name]) {
        activeLoops[name].targetVol = effVol;
        applyLoopGain(activeLoops[name]);
        return;
      }

      var rel = lookupSoundRel(name);
      if (!rel) return;
      var url = resolveCdnUrl(rel);
      if (!url) return;

      var entry = {
        name: name,
        url: url,
        targetVol: effVol,
        cancelled: false,
        src: null,
        gainNode: null,
        minigameCtx: null
      };
      activeLoops[name] = entry;
      updateActiveLoopStat();

      var sdk = getMinigameSdk();
      var startInnerLoop = function () {
        if (!sdk || entry.cancelled || activeLoops[name] !== entry) return;
        resolveMinigameAudioPath(url, rel, function (srcPath) {
          if (entry.cancelled || activeLoops[name] !== entry) return;
          try {
            var ctx = sdk.createInnerAudioContext();
            ctx.loop = true;
            ctx.src = srcPath;
            ctx.volume = (isPaused || loopsPaused || sfxVol <= 0 || masterVol <= 0) ? 0 : effVol;
            if (typeof ctx.onError === 'function') {
              ctx.onError(function () { recordAudioError(); });
            }
            entry.minigameCtx = ctx;
            if (!isPaused && !loopsPaused && sfxVol > 0 && masterVol > 0) ctx.play();
            stats.loopStarts += 1;
          } catch (e) {
            recordAudioError();
            delete activeLoops[name];
            updateActiveLoopStat();
          }
        });
      };
      if (sdk && (forceInnerAudio || typeof sdk.createWebAudioContext !== 'function')) {
        startInnerLoop();
        return;
      }

      var webCtx = ensureAudioContext();
      if (!webCtx) {
        if (sdk) startInnerLoop();
        return;
      }
      if (needsAudioResume(webCtx) && !isPaused && !audioInterrupted) {
        try {
          var rp = webCtx.resume();
          if (rp && typeof rp.catch === 'function') rp.catch(function () {});
        } catch (_) {}
      }
      loadWebAudioBuffer(url, function (activeCtx, buf) {
        if (!buf || entry.cancelled || activeLoops[name] !== entry) return;
        try {
          var src = activeCtx.createBufferSource();
          var gainNode = activeCtx.createGain();
          src.buffer = buf;
          src.loop = true;
          var startGain = (isPaused || loopsPaused || sfxVol <= 0 || masterVol <= 0) ? 0 : clampVol(entry.targetVol);
          gainNode.gain.setValueAtTime(startGain, activeCtx.currentTime);
          src.connect(gainNode);
          gainNode.connect(activeCtx.destination);
          src.start(0);
          entry.src = src;
          entry.gainNode = gainNode;
          stats.loopStarts += 1;
        } catch (e) {
          recordAudioError();
          if (activeLoops[name] === entry) {
            delete activeLoops[name];
            updateActiveLoopStat();
          }
        }
      }, rel, sdk ? startInnerLoop : null);
    },

    updateLoop: function (name, vol) {
      var entry = activeLoops[name];
      if (!entry) {
        bridge.startLoop(name, vol);
        return;
      }
      entry.targetVol = (typeof vol === 'number') ? clampVol(vol) : clampVol(masterVol * sfxVol);
      applyLoopGain(entry);
    },

    stopLoop: function (name) {
      var entry = activeLoops[name];
      if (!entry) return;
      entry.cancelled = true;
      delete activeLoops[name];
      updateActiveLoopStat();

      if (entry.src) {
        fadeAndStopWebLoop(entry);
      }
      if (entry.minigameCtx) {
        try { entry.minigameCtx.stop(); } catch (_) {}
        try { if (typeof entry.minigameCtx.destroy === 'function') entry.minigameCtx.destroy(); } catch (_) {}
      }
    },

    pauseLoops: function () {
      loopsPaused = true;
      var keys = Object.keys(activeLoops);
      for (var i = 0; i < keys.length; i++) {
        applyLoopGain(activeLoops[keys[i]]);
      }
    },

    resumeLoops: function () {
      loopsPaused = false;
      var keys = Object.keys(activeLoops);
      for (var i = 0; i < keys.length; i++) {
        applyLoopGain(activeLoops[keys[i]]);
      }
    },

    playMusic: function (name, vol) {
      var reqId = ++bgmRequestId;
      currentBgmName = name || '';
      var clampedVol = clampVol(typeof vol === 'number' ? vol : (musicVol * masterVol));
      var sdk = getMinigameSdk();
      if (!currentBgmName) {
        pendingBgm = null;
        minigameBgmUrl = '';
        if (sdk && minigameBgm) {
          try { minigameBgm.stop(); } catch (_) {}
        }
        if (bgmEl) { bgmEl.pause(); bgmEl.removeAttribute('src'); }
        return;
      }

      stats.bgmRequests += 1;
      var map = ensureSoundMap();
      if (!map) {
        pendingBgm = { name: currentBgmName, vol: clampedVol };
        return;
      }
      var rel = map[currentBgmName];
      if (!rel) return;
      pendingBgm = null;
      var url = resolveCdnUrl(rel);
      if (!url) return;

      if (sdk) {
        if (!minigameBgm) {
          minigameBgm = sdk.createInnerAudioContext();
          minigameBgm.loop = true;
          if (typeof minigameBgm.onError === 'function') {
            minigameBgm.onError(function () { recordAudioError(); });
          }
        }
        var applyMinigameBgm = function (srcPath) {
          if (reqId !== bgmRequestId || !minigameBgm) return;
          if (minigameBgmUrl !== srcPath) {
            try { minigameBgm.stop(); } catch (_) {}
            minigameBgmUrl = srcPath;
            minigameBgm.src = srcPath;
          }
          minigameBgm.volume = clampedVol;
          if (!isPaused && !audioInterrupted) {
            try { minigameBgm.play(); } catch (_) {}
          }
        };
        var gBridge = (typeof global.__esMinigameBridge !== 'undefined') ? global.__esMinigameBridge : null;
        if (gBridge && gBridge.lru && typeof gBridge.lru.fetch === 'function') {
          gBridge.lru.fetch(rel, url).then(function (localPath) {
            applyMinigameBgm(localPath || url);
          }).catch(function () {
            applyMinigameBgm(url);
          });
        } else {
          applyMinigameBgm(url);
        }
        return;
      }

      if (typeof Audio !== 'undefined') {
        if (!bgmEl) {
          bgmEl = new Audio();
          bgmEl.loop = true;
          bgmEl.preload = 'auto';
        }
        if (bgmEl.getAttribute('data-es-url') !== url) {
          bgmEl.setAttribute('data-es-url', url);
          bgmEl.src = url;
        }
        bgmEl.volume = clampedVol;
        if (!isPaused) {
          var p = bgmEl.play();
          if (p && typeof p.catch === 'function') p.catch(function () {});
        }
      }
    },

    setVolume: function (master, music, sfx) {
      if (typeof master === 'number') masterVol = clampVol(master);
      if (typeof music === 'number') musicVol = clampVol(music);
      if (typeof sfx === 'number') sfxVol = clampVol(sfx);
      var effectiveMusic = clampVol(masterVol * musicVol);
      if (bgmEl) bgmEl.volume = effectiveMusic;
      if (minigameBgm) minigameBgm.volume = effectiveMusic;
      var keys = Object.keys(activeLoops);
      for (var i = 0; i < keys.length; i++) {
        applyLoopGain(activeLoops[keys[i]]);
      }
    },

    pauseAll: function () {
      isPaused = true;
      if (bgmEl && !bgmEl.paused) bgmEl.pause();
      if (minigameBgm && typeof minigameBgm.pause === 'function') minigameBgm.pause();
      var keys = Object.keys(activeLoops);
      for (var i = 0; i < keys.length; i++) {
        applyLoopGain(activeLoops[keys[i]]);
      }
      if (audioCtx && audioCtx.state === 'running') audioCtx.suspend().catch(function () {});
    },

    resumeAll: function () {
      isPaused = false;
      if (audioInterrupted) return;
      if (needsAudioResume(audioCtx)) {
        try {
          var rp = audioCtx.resume();
          if (rp && typeof rp.catch === 'function') rp.catch(function () {});
        } catch (_) {}
      }
      var keys = Object.keys(activeLoops);
      for (var i = 0; i < keys.length; i++) {
        applyLoopGain(activeLoops[keys[i]]);
      }
      if (bgmEl && currentBgmName) {
        var p = bgmEl.play();
        if (p && typeof p.catch === 'function') p.catch(function () {});
      }
      if (minigameBgm && currentBgmName && minigameBgmUrl && typeof minigameBgm.play === 'function') minigameBgm.play();
    }
  };

  global.__esAudioBridge = bridge;
})(typeof globalThis !== 'undefined' ? globalThis : (typeof GameGlobal !== 'undefined' ? GameGlobal : window));
