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

  // 1. Unify global references
  g.globalThis = g;
  g.window = g;
  g.self = g;
  g.top = g;
  g.parent = g;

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

  // 4. Viewport info
  var sysInfo = { windowWidth: 1280, windowHeight: 720, screenWidth: 1280, screenHeight: 720, pixelRatio: 1, platform: 'devtools' };
  if (sdk && typeof sdk.getSystemInfoSync === 'function') {
    try {
      var info = sdk.getSystemInfoSync();
      if (info) {
        sysInfo.windowWidth = info.windowWidth || info.screenWidth || 1280;
        sysInfo.windowHeight = info.windowHeight || info.screenHeight || 720;
        sysInfo.screenWidth = info.screenWidth || sysInfo.windowWidth;
        sysInfo.screenHeight = info.screenHeight || sysInfo.windowHeight;
        sysInfo.pixelRatio = info.pixelRatio || 1;
        sysInfo.platform = info.platform || 'minigame';
      }
    } catch (_) {}
  }

  g.innerWidth = sysInfo.windowWidth;
  g.innerHeight = sysInfo.windowHeight;
  g.devicePixelRatio = sysInfo.pixelRatio;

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
      c.id = 'canvas';
      c.clientWidth = sysInfo.windowWidth;
      c.clientHeight = sysInfo.windowHeight;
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
    var bindTouch = function (wxFn, domType) {
      if (typeof sdk[wxFn] !== 'function') return;
      sdk[wxFn](function (e) {
        c.dispatchEvent({
          type: domType,
          target: c,
          currentTarget: c,
          touches: (e && e.touches) || [],
          targetTouches: (e && e.touches) || [],
          changedTouches: (e && e.changedTouches) || [],
          timeStamp: (e && e.timeStamp) || Date.now(),
          preventDefault: function () {},
          stopPropagation: function () {}
        });
      });
    };
    bindTouch('onTouchStart', 'touchstart');
    bindTouch('onTouchMove', 'touchmove');
    bindTouch('onTouchEnd', 'touchend');
    bindTouch('onTouchCancel', 'touchcancel');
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
})(typeof globalThis !== 'undefined' ? globalThis : this);
