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
    errors: 0
  };
  global.__esAudioStats = stats;

  var soundMap = null;
  var soundMapLoading = false;
  var lastSfxTime = Object.create(null);
  var SFX_THROTTLE_MS = 60;

  var masterVol = 1.0;
  var musicVol = 1.0;
  var sfxVol = 1.0;
  var isPaused = false;

  // Web Audio state
  var audioCtx = null;
  var sfxBufferCache = Object.create(null);
  var sfxFetching = Object.create(null);
  var bgmEl = null;
  var currentBgmName = '';

  // Minigame InnerAudioContext pool
  var MINIGAME_SFX_POOL_MAX = 6;
  var minigameSfxPool = [];
  var minigameSfxIdx = 0;
  var minigameBgm = null;

  function getMinigameSdk() {
    if (typeof wx !== 'undefined' && wx && typeof wx.createInnerAudioContext === 'function') return wx;
    if (typeof tt !== 'undefined' && tt && typeof tt.createInnerAudioContext === 'function') return tt;
    return null;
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
      return soundMap;
    }
    if (typeof global.Module !== 'undefined' && global.Module.FS) {
      try {
        var raw = global.Module.FS.readFile('/asset_index.json', { encoding: 'utf8' });
        var parsed = JSON.parse(raw);
        if (parsed && parsed.sounds) {
          soundMap = parsed.sounds;
          return soundMap;
        }
      } catch (_) {}
    }
    if (!soundMapLoading && typeof fetch === 'function') {
      soundMapLoading = true;
      fetch(resolveCdnUrl('asset_index.json'))
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (json) {
          if (json && json.sounds) soundMap = json.sounds;
        })
        .catch(function () {})
        .finally(function () { soundMapLoading = false; });
    }
    return null;
  }

  function lookupSoundUrl(name) {
    var map = ensureSoundMap();
    if (!map || !name) return '';
    var rel = map[name];
    return rel ? resolveCdnUrl(rel) : '';
  }

  function ensureAudioContext() {
    if (audioCtx) return audioCtx;
    var Ctx = global.AudioContext || global.webkitAudioContext;
    if (!Ctx) return null;
    try {
      audioCtx = new Ctx();
    } catch (e) {
      stats.errors += 1;
      return null;
    }
    return audioCtx;
  }

  function unlockWebAudio() {
    if (audioCtx && audioCtx.state === 'suspended') {
      audioCtx.resume().catch(function () {});
    }
    if (bgmEl && bgmEl.paused && currentBgmName && !isPaused) {
      var p = bgmEl.play();
      if (p && typeof p.catch === 'function') p.catch(function () {});
    }
  }

  if (typeof document !== 'undefined') {
    ['pointerdown', 'keydown', 'touchstart'].forEach(function (ev) {
      document.addEventListener(ev, unlockWebAudio, { passive: true, capture: true });
    });
  }

  function playWebSfx(url, vol) {
    var ctx = ensureAudioContext();
    if (!ctx) return;
    if (ctx.state === 'suspended') {
      ctx.resume().catch(function () {});
    }
    var playBuf = function (buf) {
      if (!buf || isPaused) return;
      try {
        var src = ctx.createBufferSource();
        var gainNode = ctx.createGain();
        src.buffer = buf;
        gainNode.gain.value = Math.max(0, Math.min(1, vol));
        src.connect(gainNode);
        gainNode.connect(ctx.destination);
        src.start(0);
        stats.sfxPlayed += 1;
      } catch (e) {
        stats.errors += 1;
      }
    };

    if (sfxBufferCache[url]) {
      playBuf(sfxBufferCache[url]);
      return;
    }
    if (sfxFetching[url]) return;
    sfxFetching[url] = true;
    fetch(url)
      .then(function (resp) {
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        return resp.arrayBuffer();
      })
      .then(function (arr) {
        return ctx.decodeAudioData(arr);
      })
      .then(function (decoded) {
        sfxBufferCache[url] = decoded;
        playBuf(decoded);
      })
      .catch(function () {
        stats.errors += 1;
      })
      .finally(function () {
        delete sfxFetching[url];
      });
  }

  function playMinigameSfx(sdk, url, vol) {
    try {
      if (minigameSfxPool.length < MINIGAME_SFX_POOL_MAX) {
        var inst = sdk.createInnerAudioContext();
        minigameSfxPool.push(inst);
      }
      var player = minigameSfxPool[minigameSfxIdx % minigameSfxPool.length];
      minigameSfxIdx = (minigameSfxIdx + 1) % minigameSfxPool.length;
      player.stop();
      player.src = url;
      player.volume = Math.max(0, Math.min(1, vol));
      player.play();
      stats.sfxPlayed += 1;
    } catch (e) {
      stats.errors += 1;
    }
  }

  var bridge = {
    playSfx: function (name, vol) {
      if (isPaused || !name) return;
      var now = Date.now();
      if (lastSfxTime[name] && (now - lastSfxTime[name]) < SFX_THROTTLE_MS) return;
      lastSfxTime[name] = now;

      stats.sfxRequests += 1;
      var url = lookupSoundUrl(name);
      if (!url) return;

      var sdk = getMinigameSdk();
      if (sdk) {
        playMinigameSfx(sdk, url, vol);
      } else {
        playWebSfx(url, vol);
      }
    },

    playMusic: function (name, vol) {
      currentBgmName = name || '';
      var clampedVol = Math.max(0, Math.min(1, typeof vol === 'number' ? vol : (musicVol * masterVol)));
      var sdk = getMinigameSdk();
      if (!currentBgmName) {
        if (sdk && minigameBgm) minigameBgm.stop();
        if (bgmEl) { bgmEl.pause(); bgmEl.removeAttribute('src'); }
        return;
      }

      stats.bgmRequests += 1;
      var url = lookupSoundUrl(currentBgmName);
      if (!url) return;

      if (sdk) {
        if (!minigameBgm) {
          minigameBgm = sdk.createInnerAudioContext();
          minigameBgm.loop = true;
        }
        minigameBgm.src = url;
        minigameBgm.volume = clampedVol;
        if (!isPaused) minigameBgm.play();
        return;
      }

      if (typeof Audio !== 'undefined') {
        if (!bgmEl) {
          bgmEl = new Audio();
          bgmEl.loop = true;
          bgmEl.preload = 'auto';
        }
        bgmEl.src = url;
        bgmEl.volume = clampedVol;
        if (!isPaused) {
          var p = bgmEl.play();
          if (p && typeof p.catch === 'function') p.catch(function () {});
        }
      }
    },

    setVolume: function (master, music, sfx) {
      if (typeof master === 'number') masterVol = master;
      if (typeof music === 'number') musicVol = music;
      if (typeof sfx === 'number') sfxVol = sfx;
      var effectiveMusic = Math.max(0, Math.min(1, masterVol * musicVol));
      if (bgmEl) bgmEl.volume = effectiveMusic;
      if (minigameBgm) minigameBgm.volume = effectiveMusic;
    },

    pauseAll: function () {
      isPaused = true;
      if (bgmEl && !bgmEl.paused) bgmEl.pause();
      if (minigameBgm && typeof minigameBgm.pause === 'function') minigameBgm.pause();
      if (audioCtx && audioCtx.state === 'running') audioCtx.suspend().catch(function () {});
    },

    resumeAll: function () {
      isPaused = false;
      if (audioCtx && audioCtx.state === 'suspended') audioCtx.resume().catch(function () {});
      if (bgmEl && currentBgmName) {
        var p = bgmEl.play();
        if (p && typeof p.catch === 'function') p.catch(function () {});
      }
      if (minigameBgm && currentBgmName && typeof minigameBgm.play === 'function') minigameBgm.play();
    }
  };

  global.__esAudioBridge = bridge;
})(typeof window !== 'undefined' ? window : globalThis);
