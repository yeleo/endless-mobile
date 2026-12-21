/**
 * Lightweight DOM-less adapter for WeChat (wx) / Douyin (tt) minigame sandboxes.
 * MUST execute BEFORE require("./endless-sky-web.js").
 * Provides only what Emscripten 7.0.5 + SDL2 GLES/WebGL2 actually call:
 *  - GameGlobal.window = GameGlobal; GameGlobal.self = GameGlobal; GameGlobal.globalThis = GameGlobal
 *  - GameGlobal.WebAssembly = WXWebAssembly (or TTWebAssembly)
 *  - Wrapped main screen canvas with addEventListener/removeEventListener/getBoundingClientRect/focus/style
 *  - wx.onTouchStart/Move/End/Cancel -> canvas TouchEvent bridge
 *  - Minimal document / navigator / location / performance / TextDecoder / TextEncoder shims
 */
(function (root) {
  'use strict';

  var g = typeof GameGlobal !== 'undefined' ? GameGlobal : (typeof globalThis !== 'undefined' ? globalThis : root);
  var sdk = (typeof wx !== 'undefined' && wx) ? wx : ((typeof tt !== 'undefined' && tt) ? tt : null);

  function safeSet(obj, key, val, onlyIfMissing) {
    try {
      if (onlyIfMissing && typeof obj[key] !== 'undefined') return;
      var desc = Object.getOwnPropertyDescriptor(obj, key);
      if (desc && !desc.writable && !desc.set) {
        if (desc.configurable) {
          Object.defineProperty(obj, key, { value: val, writable: true, configurable: true });
        }
        return;
      }
      obj[key] = val;
    } catch (_) {}
  }

  // 1. Unify global references (skip getter-only globals in WeChat DevTools)
  safeSet(g, 'globalThis', g, true);
  safeSet(g, 'window', g, true);
  safeSet(g, 'self', g, true);
  safeSet(g, 'top', g, true);
  safeSet(g, 'parent', g, true);

  // 2. Expose WebAssembly alias for Emscripten glue
  if (typeof g.WebAssembly === 'undefined') {
    if (typeof WXWebAssembly !== 'undefined') g.WebAssembly = WXWebAssembly;
    else if (typeof TTWebAssembly !== 'undefined') g.WebAssembly = TTWebAssembly;
  }

  // 3. Minimal event target mixin
  function createEventTarget() {
    var listeners = Object.create(null);
    return {
      addEventListener: function (type, fn) {
        if (typeof fn !== 'function') return;
        if (!listeners[type]) listeners[type] = [];
        if (listeners[type].indexOf(fn) === -1) listeners[type].push(fn);
      },
      removeEventListener: function (type, fn) {
        var list = listeners[type];
        if (!list) return;
        var idx = list.indexOf(fn);
        if (idx >= 0) list.splice(idx, 1);
      },
      dispatchEvent: function (evt) {
        if (!evt || !evt.type) return true;
        var list = listeners[evt.type];
        if (!list || list.length === 0) return true;
        if (typeof evt.preventDefault !== 'function') evt.preventDefault = function () {};
        if (typeof evt.stopPropagation !== 'function') evt.stopPropagation = function () {};
        if (!evt.target) evt.target = this;
        var copy = list.slice();
        for (var i = 0; i < copy.length; i++) {
          try { copy[i].call(this, evt); } catch (_) {}
        }
        return true;
      }
    };
  }

  // 4. Viewport & SafeArea info
  var sysInfo = { windowWidth: 1280, windowHeight: 720, screenWidth: 1280, screenHeight: 720, pixelRatio: 1, platform: 'devtools' };
  function computeSafeArea(winInfo, menuRect) {
    var w = (winInfo && winInfo.windowWidth) || sysInfo.windowWidth || 1280;
    var h = (winInfo && winInfo.windowHeight) || sysInfo.windowHeight || 720;
    var sa = (winInfo && winInfo.safeArea) || null;
    var safeLeft = sa && typeof sa.left === 'number' ? Math.max(0, sa.left) : 0;
    var safeRight = sa && typeof sa.right === 'number' ? Math.max(0, w - sa.right) : 0;
    var safeTop = sa && typeof sa.top === 'number' ? Math.max(0, sa.top) : 0;
    var safeBottom = sa && typeof sa.bottom === 'number' ? Math.max(0, h - sa.bottom) : 0;
    var capsuleAvoidTop = 0;
    if (menuRect && typeof menuRect.bottom === 'number' && menuRect.bottom > 0) {
      capsuleAvoidTop = Math.max(48, Math.ceil(menuRect.bottom + 4));
    } else if (sdk) {
      capsuleAvoidTop = 48;
    }
    return {
      windowWidth: w,
      windowHeight: h,
      safeLeft: safeLeft,
      safeRight: safeRight,
      safeTop: safeTop,
      safeBottom: safeBottom,
      capsuleAvoidTop: capsuleAvoidTop
    };
  }
  function updateSafeArea() {
    var runtimeSdk = sdk || ((typeof wx !== 'undefined' && wx) ? wx : ((typeof tt !== 'undefined' && tt) ? tt : null));
    var winInfo = null;
    var menuRect = null;
    if (runtimeSdk) {
      if (typeof runtimeSdk.getWindowInfo === 'function') {
        try { winInfo = runtimeSdk.getWindowInfo(); } catch (_) {}
      }
      if (!winInfo && typeof runtimeSdk.getSystemInfoSync === 'function') {
        try { winInfo = runtimeSdk.getSystemInfoSync(); } catch (_) {}
      }
      if (typeof runtimeSdk.getMenuButtonBoundingClientRect === 'function') {
        try { menuRect = runtimeSdk.getMenuButtonBoundingClientRect(); } catch (_) {}
      }
    }
    if (winInfo) {
      sysInfo.windowWidth = winInfo.windowWidth || winInfo.screenWidth || sysInfo.windowWidth;
      sysInfo.windowHeight = winInfo.windowHeight || winInfo.screenHeight || sysInfo.windowHeight;
      sysInfo.screenWidth = winInfo.screenWidth || sysInfo.windowWidth;
      sysInfo.screenHeight = winInfo.screenHeight || sysInfo.windowHeight;
      sysInfo.pixelRatio = winInfo.pixelRatio || sysInfo.pixelRatio;
      sysInfo.platform = winInfo.platform || sysInfo.platform;
    }
    if (runtimeSdk) {
      var safe = computeSafeArea(winInfo || sysInfo, menuRect);
      safeSet(g, '__esSafeArea', safe, false);
      if (typeof globalThis !== 'undefined' && globalThis !== g) safeSet(globalThis, '__esSafeArea', safe, false);
      if (typeof GameGlobal !== 'undefined' && GameGlobal !== g) safeSet(GameGlobal, '__esSafeArea', safe, false);
      if (typeof window !== 'undefined' && window !== g) safeSet(window, '__esSafeArea', safe, false);
    }
  }
  updateSafeArea();
  safeSet(g, '__esUpdateSafeArea', updateSafeArea, false);
  if (typeof globalThis !== 'undefined' && globalThis !== g) safeSet(globalThis, '__esUpdateSafeArea', updateSafeArea, false);
  if (typeof GameGlobal !== 'undefined' && GameGlobal !== g) safeSet(GameGlobal, '__esUpdateSafeArea', updateSafeArea, false);

  safeSet(g, 'innerWidth', sysInfo.windowWidth, false);
  safeSet(g, 'innerHeight', sysInfo.windowHeight, false);
  safeSet(g, 'outerWidth', sysInfo.windowWidth, false);
  safeSet(g, 'outerHeight', sysInfo.windowHeight, false);
  safeSet(g, 'devicePixelRatio', sysInfo.pixelRatio, false);
  safeSet(g, 'scrollX', 0, true);
  safeSet(g, 'scrollY', 0, true);
  safeSet(g, 'pageXOffset', 0, true);
  safeSet(g, 'pageYOffset', 0, true);
  safeSet(g, 'screen', {
    width: sysInfo.screenWidth,
    height: sysInfo.screenHeight,
    availWidth: sysInfo.screenWidth,
    availHeight: sysInfo.screenHeight,
    colorDepth: 24,
    pixelDepth: 24
  }, true);
  if (typeof g.performance === 'undefined' || typeof g.performance.now !== 'function') {
    var wxPerf = (sdk && typeof sdk.getPerformance === 'function') ? sdk.getPerformance() : null;
    if (wxPerf && typeof wxPerf.now === 'function') {
      g.performance = wxPerf;
    } else {
      var perfStart = Date.now();
      g.performance = { now: function () { return Date.now() - perfStart; } };
    }
  }
  if (typeof g.requestAnimationFrame !== 'function') {
    g.requestAnimationFrame = function (cb) {
      return setTimeout(function () { cb(g.performance.now()); }, 16);
    };
  }
  if (typeof g.cancelAnimationFrame !== 'function') {
    g.cancelAnimationFrame = function (id) { clearTimeout(id); };
  }

  // 5. Patch main screen canvas
  var winEvents = createEventTarget();
  g.addEventListener = g.addEventListener || winEvents.addEventListener;
  g.removeEventListener = g.removeEventListener || winEvents.removeEventListener;
  g.dispatchEvent = g.dispatchEvent || winEvents.dispatchEvent;

  function patchCanvas(c, isMain) {
    if (!c) return c;
    var et = createEventTarget();
    if (typeof c.addEventListener !== 'function') c.addEventListener = et.addEventListener;
    if (typeof c.removeEventListener !== 'function') c.removeEventListener = et.removeEventListener;
    if (typeof c.dispatchEvent !== 'function') c.dispatchEvent = et.dispatchEvent;
    if (typeof c.focus !== 'function') c.focus = function () {};
    if (typeof c.blur !== 'function') c.blur = function () {};
    if (typeof c.setAttribute !== 'function') c.setAttribute = function () {};
    if (typeof c.getBoundingClientRect !== 'function') {
      c.getBoundingClientRect = function () {
        var w = isMain ? sysInfo.windowWidth : (c.width || 0);
        var h = isMain ? sysInfo.windowHeight : (c.height || 0);
        return { x: 0, y: 0, left: 0, top: 0, right: w, bottom: h, width: w, height: h };
      };
    }
    if (!c.style) c.style = {};
    if (isMain) {
      safeSet(c, 'id', 'canvas', true);
      safeSet(c, 'clientWidth', sysInfo.windowWidth, false);
      safeSet(c, 'clientHeight', sysInfo.windowHeight, false);
      if (!c.width) c.width = Math.round(sysInfo.windowWidth * sysInfo.pixelRatio);
      if (!c.height) c.height = Math.round(sysInfo.windowHeight * sysInfo.pixelRatio);
    }
    return c;
  }

  var mainCanvas = null;
  function getMainCanvas() {
    if (mainCanvas) return mainCanvas;
    if (sdk && typeof sdk.createCanvas === 'function') {
      mainCanvas = patchCanvas(sdk.createCanvas(), true);
    } else {
      mainCanvas = patchCanvas({ width: sysInfo.windowWidth, height: sysInfo.windowHeight, getContext: function () { return null; } }, true);
    }
    return mainCanvas;
  }

  // Eagerly create and bind the single main screen canvas
  if (sdk && typeof sdk.createCanvas === 'function') {
    var c = getMainCanvas();
    var normalizeTouches = function (list) {
      if (!list || !list.length) return [];
      var out = [];
      for (var i = 0; i < list.length; i++) {
        var t = list[i] || {};
        var cx = typeof t.clientX === 'number' ? t.clientX : (typeof t.x === 'number' ? t.x : 0);
        var cy = typeof t.clientY === 'number' ? t.clientY : (typeof t.y === 'number' ? t.y : 0);
        out.push({
          identifier: typeof t.identifier === 'number' ? t.identifier : i,
          clientX: cx,
          clientY: cy,
          pageX: typeof t.pageX === 'number' ? t.pageX : cx,
          pageY: typeof t.pageY === 'number' ? t.pageY : cy,
          screenX: typeof t.screenX === 'number' ? t.screenX : cx,
          screenY: typeof t.screenY === 'number' ? t.screenY : cy,
          force: typeof t.force === 'number' ? t.force : 1,
          target: c
        });
      }
      return out;
    };
    var makeDomEvent = function (type, target, props) {
      var evt;
      var EvtCtor = (typeof g.Event === 'function') ? g.Event : (typeof Event === 'function' ? Event : null);
      if (EvtCtor) {
        try {
          evt = new EvtCtor(type, { bubbles: true, cancelable: true });
        } catch (_) {
          evt = { type: type, target: target, currentTarget: target, preventDefault: function () {}, stopPropagation: function () {} };
        }
      } else {
        evt = { type: type, target: target, currentTarget: target, preventDefault: function () {}, stopPropagation: function () {} };
      }
      if (props) {
        var keys = Object.keys(props);
        for (var i = 0; i < keys.length; i++) {
          var k = keys[i];
          try {
            Object.defineProperty(evt, k, { value: props[k], configurable: true, enumerable: true, writable: true });
          } catch (_) {
            try { evt[k] = props[k]; } catch (__) {}
          }
        }
      }
      return evt;
    };
    var bindTouch = function (wxFn, domType) {
      if (typeof sdk[wxFn] !== 'function') return;
      sdk[wxFn](function (e) {
        var touches = normalizeTouches(e && e.touches);
        var changed = normalizeTouches(e && e.changedTouches);
        var evt = makeDomEvent(domType, c, {
          touches: touches,
          targetTouches: touches,
          changedTouches: changed,
          timeStamp: (e && e.timeStamp) || Date.now()
        });
        try {
          c.dispatchEvent(evt);
        } catch (_) {}
      });
    };
    bindTouch('onTouchStart', 'touchstart');
    bindTouch('onTouchMove', 'touchmove');
    bindTouch('onTouchEnd', 'touchend');
    bindTouch('onTouchCancel', 'touchcancel');
    if (typeof sdk.onWindowResize === 'function') {
      sdk.onWindowResize(function (res) {
        var w = (res && res.windowWidth) || sysInfo.windowWidth;
        var h = (res && res.windowHeight) || sysInfo.windowHeight;
        sysInfo.windowWidth = w;
        sysInfo.windowHeight = h;
        updateSafeArea();
        safeSet(g, 'innerWidth', w, false);
        safeSet(g, 'innerHeight', h, false);
        safeSet(g, 'outerWidth', w, false);
        safeSet(g, 'outerHeight', h, false);
        try {
          if (g.screen) {
            g.screen.width = w;
            g.screen.height = h;
            g.screen.availWidth = w;
            g.screen.availHeight = h;
          }
        } catch (_) {}
        safeSet(c, 'clientWidth', w, false);
        safeSet(c, 'clientHeight', h, false);
        c.width = Math.round(w * sysInfo.pixelRatio);
        c.height = Math.round(h * sysInfo.pixelRatio);
        try {
          g.dispatchEvent(makeDomEvent('resize', g, null));
        } catch (_) {}
      });
    }
  }

  g.__esMainCanvas = getMainCanvas();

  // 6. Minimal document shim
  if (typeof g.document === 'undefined') {
    var docEvents = createEventTarget();
    var dummyEl = function (tag) {
      var et = createEventTarget();
      return {
        tagName: String(tag || 'DIV').toUpperCase(),
        style: {},
        children: [],
        addEventListener: et.addEventListener,
        removeEventListener: et.removeEventListener,
        dispatchEvent: et.dispatchEvent,
        appendChild: function (child) { this.children.push(child); return child; },
        removeChild: function (child) { return child; },
        setAttribute: function () {},
        getAttribute: function () { return null; },
        focus: function () {},
        blur: function () {},
        getBoundingClientRect: function () { return { x: 0, y: 0, left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
      };
    };
    g.document = {
      readyState: 'complete',
      visibilityState: 'visible',
      hidden: false,
      pointerLockElement: null,
      fullscreenElement: null,
      body: dummyEl('BODY'),
      head: dummyEl('HEAD'),
      documentElement: dummyEl('HTML'),
      addEventListener: docEvents.addEventListener,
      removeEventListener: docEvents.removeEventListener,
      dispatchEvent: docEvents.dispatchEvent,
      getElementById: function (id) {
        if (id === 'canvas') return getMainCanvas();
        return null;
      },
      querySelector: function (sel) {
        if (sel === '#canvas' || sel === 'canvas') return getMainCanvas();
        return null;
      },
      createElement: function (tag) {
        if (String(tag).toLowerCase() === 'canvas') {
          if (sdk && typeof sdk.createCanvas === 'function') {
            return patchCanvas(sdk.createCanvas(), false);
          }
          return patchCanvas(dummyEl('CANVAS'), false);
        }
        return dummyEl(tag);
      },
      createTextNode: function (text) { return { nodeType: 3, textContent: text }; },
      exitFullscreen: function () { return Promise.resolve(); },
      exitPointerLock: function () {}
    };
  } else {
    // WeChat DevTools provides a partial `document` without querySelector / canvas lookup.
    var origGetById = typeof g.document.getElementById === 'function' ? g.document.getElementById.bind(g.document) : null;
    safeSet(g.document, 'getElementById', function (id) {
      if (id === 'canvas') return getMainCanvas();
      return origGetById ? origGetById(id) : null;
    }, false);
    var origQuery = typeof g.document.querySelector === 'function' ? g.document.querySelector.bind(g.document) : null;
    if (!origQuery) {
      safeSet(g.document, 'querySelector', function (sel) {
        if (sel === '#canvas' || sel === 'canvas') return getMainCanvas();
        return null;
      }, false);
    } else {
      safeSet(g.document, 'querySelector', function (sel) {
        if (sel === '#canvas' || sel === 'canvas') return getMainCanvas();
        return origQuery(sel);
      }, false);
    }
    var docFallbackEvents = createEventTarget();
    if (typeof g.document.addEventListener !== 'function') safeSet(g.document, 'addEventListener', docFallbackEvents.addEventListener, false);
    if (typeof g.document.removeEventListener !== 'function') safeSet(g.document, 'removeEventListener', docFallbackEvents.removeEventListener, false);
    if (typeof g.document.dispatchEvent !== 'function') safeSet(g.document, 'dispatchEvent', docFallbackEvents.dispatchEvent, false);
    if (typeof g.document.exitFullscreen !== 'function') safeSet(g.document, 'exitFullscreen', function () { return Promise.resolve(); }, false);
    if (typeof g.document.exitPointerLock !== 'function') safeSet(g.document, 'exitPointerLock', function () {}, false);
    safeSet(g.document, 'title', '', false);
  }

  // 7. Minimal navigator & location shims
  if (typeof g.navigator === 'undefined') {
    g.navigator = {
      userAgent: 'WeChatMinigame/' + sysInfo.platform,
      language: 'zh-CN',
      languages: ['zh-CN'],
      platform: sysInfo.platform,
      maxTouchPoints: 5,
      onLine: true
    };
  }
  if (typeof g.location === 'undefined') {
    g.location = {
      href: 'https://minigame.local/',
      protocol: 'https:',
      host: 'minigame.local',
      hostname: 'minigame.local',
      pathname: '/',
      search: '',
      hash: ''
    };
  }

  // 8. Pure JS UTF-8 TextDecoder / TextEncoder fallback (for older iOS JSC)
  if (typeof g.TextEncoder === 'undefined') {
    g.TextEncoder = function TextEncoder() {};
    g.TextEncoder.prototype.encode = function (str) {
      var s = String(str || '');
      var bytes = [];
      for (var i = 0; i < s.length; i++) {
        var code = s.charCodeAt(i);
        if (code < 0x80) {
          bytes.push(code);
        } else if (code < 0x800) {
          bytes.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f));
        } else if (code >= 0xd800 && code <= 0xdbff && i + 1 < s.length) {
          var low = s.charCodeAt(++i);
          var cp = 0x10000 + (((code & 0x3ff) << 10) | (low & 0x3ff));
          bytes.push(
            0xf0 | (cp >> 18),
            0x80 | ((cp >> 12) & 0x3f),
            0x80 | ((cp >> 6) & 0x3f),
            0x80 | (cp & 0x3f)
          );
        } else {
          bytes.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f));
        }
      }
      return new Uint8Array(bytes);
    };
  }

  if (typeof g.TextDecoder === 'undefined') {
    g.TextDecoder = function TextDecoder() {};
    g.TextDecoder.prototype.decode = function (input) {
      if (!input) return '';
      var bytes = input instanceof Uint8Array ? input : new Uint8Array(input.buffer || input, input.byteOffset || 0, input.byteLength);
      var out = '';
      var i = 0;
      while (i < bytes.length) {
        var b0 = bytes[i++];
        if (b0 < 0x80) {
          out += String.fromCharCode(b0);
        } else if (b0 < 0xe0) {
          var b1 = bytes[i++] & 0x3f;
          out += String.fromCharCode(((b0 & 0x1f) << 6) | b1);
        } else if (b0 < 0xf0) {
          var b1 = bytes[i++] & 0x3f;
          var b2 = bytes[i++] & 0x3f;
          out += String.fromCharCode(((b0 & 0x0f) << 12) | (b1 << 6) | b2);
        } else {
          var b1 = bytes[i++] & 0x3f;
          var b2 = bytes[i++] & 0x3f;
          var b3 = bytes[i++] & 0x3f;
          var cp = (((b0 & 0x07) << 18) | (b1 << 12) | (b2 << 6) | b3) - 0x10000;
          out += String.fromCharCode(0xd800 + (cp >> 10), 0xdc00 + (cp & 0x3ff));
        }
      }
      return out;
    };
  }

  // Polyfill crypto.getRandomValues for Emscripten getentropy() / EsUuid / std::random_device
  // on WeChat/Douyin minigames (which do not expose a global Web Crypto API).
  if (typeof g.crypto === 'undefined' || !g.crypto || typeof g.crypto.getRandomValues !== 'function') {
    var cryptoPolyfill = {
      getRandomValues: function (arr) {
        if (!arr || typeof arr.byteLength !== 'number') return arr;
        var bytes = new Uint8Array(arr.buffer, arr.byteOffset, arr.byteLength);
        if (sdk && typeof sdk.getRandomValues === 'function') {
          try {
            sdk.getRandomValues({
              length: bytes.byteLength,
              success: function () {}
            });
          } catch (_) {}
        }
        for (var i = 0; i < bytes.byteLength; i++) {
          bytes[i] = Math.floor(Math.random() * 256);
        }
        return arr;
      }
    };
    safeSet(g, 'crypto', cryptoPolyfill);
    if (typeof globalThis !== 'undefined' && globalThis !== g) {
      safeSet(globalThis, 'crypto', cryptoPolyfill);
    }
  }
})(typeof globalThis !== 'undefined' ? globalThis : this);
