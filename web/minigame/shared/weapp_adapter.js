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

  // 2. Expose WebAssembly alias and ensure WebAssembly.RuntimeError exists for Emscripten glue.
  // (Android WeChat WXWebAssembly may omit RuntimeError, turning abort() into a secondary TypeError.)
  if (typeof g.WebAssembly === 'undefined') {
    if (typeof WXWebAssembly !== 'undefined') g.WebAssembly = WXWebAssembly;
    else if (typeof TTWebAssembly !== 'undefined') g.WebAssembly = TTWebAssembly;
  }
  (function ensureWebAssemblyRuntimeError() {
    class RuntimeError extends Error {
      constructor(message) {
        super(message);
        this.name = 'RuntimeError';
      }
    }
    if (typeof g.WebAssembly === 'undefined' || !g.WebAssembly) {
      var shimWA = { RuntimeError: RuntimeError };
      safeSet(g, 'WebAssembly', shimWA, false);
      if (typeof globalThis !== 'undefined' && globalThis !== g) safeSet(globalThis, 'WebAssembly', shimWA, false);
      if (typeof window !== 'undefined' && window !== g) safeSet(window, 'WebAssembly', shimWA, false);
      return;
    }
    if (typeof g.WebAssembly.RuntimeError === 'function') return;
    try {
      g.WebAssembly.RuntimeError = RuntimeError;
    } catch (_) {}
    if (typeof g.WebAssembly.RuntimeError !== 'function') {
      try {
        Object.defineProperty(g.WebAssembly, 'RuntimeError', {
          value: RuntimeError,
          writable: true,
          configurable: true,
          enumerable: false
        });
      } catch (_) {}
    }
    if (typeof g.WebAssembly.RuntimeError !== 'function') {
      // Handle frozen / non-extensible WXWebAssembly objects without mutating the native object.
      var origWA = g.WebAssembly;
      var wrappedWA = {
        RuntimeError: RuntimeError,
        instantiate: typeof origWA.instantiate === 'function' ? origWA.instantiate.bind(origWA) : undefined,
        compile: typeof origWA.compile === 'function' ? origWA.compile.bind(origWA) : undefined,
        validate: typeof origWA.validate === 'function' ? origWA.validate.bind(origWA) : undefined,
        Module: origWA.Module,
        Instance: origWA.Instance,
        Memory: origWA.Memory,
        Table: origWA.Table,
        Global: origWA.Global,
        CompileError: origWA.CompileError || Error,
        LinkError: origWA.LinkError || Error
      };
      safeSet(g, 'WebAssembly', wrappedWA, false);
      if (typeof globalThis !== 'undefined' && globalThis !== g) safeSet(globalThis, 'WebAssembly', wrappedWA, false);
      if (typeof window !== 'undefined' && window !== g) safeSet(window, 'WebAssembly', wrappedWA, false);
    }
  })();

  // 2b. Polyfill missing WebGL / DOM global constructors for Android/iOS minigames
  // (e.g. Emscripten's getContextSafariWebGL2Fixed does `gl instanceof WebGLRenderingContext`,
  // and glGetIndexed/glGetFramebufferAttachmentParameter check WebGLBuffer/Renderbuffer/Texture).
  // CRITICAL: Do NOT call canvas.getContext() eagerly here (would lock contextAttributes).
  var _webgl1CtxSet = typeof WeakSet === 'function' ? new WeakSet() : null;
  var _webgl2CtxSet = typeof WeakSet === 'function' ? new WeakSet() : null;
  var _realWebgl1Ctor = null;
  var _realWebgl2Ctor = null;
  var _isWebGL2Like = function (inst) {
    if (!inst || typeof inst !== 'object') return false;
    if (_webgl2CtxSet && _webgl2CtxSet.has(inst)) return true;
    if (_webgl1CtxSet && _webgl1CtxSet.has(inst)) return false;
    if (_realWebgl2Ctor && _realWebgl2Ctor !== Object && inst.constructor === _realWebgl2Ctor) return true;
    return typeof inst.texImage3D === 'function' || typeof inst.createVertexArray === 'function' || typeof inst.bindVertexArray === 'function';
  };
  var _isWebGL1Like = function (inst) {
    if (!inst || typeof inst !== 'object') return false;
    if (_webgl1CtxSet && _webgl1CtxSet.has(inst)) return true;
    if (_webgl2CtxSet && _webgl2CtxSet.has(inst)) return false;
    if (_realWebgl1Ctor && _realWebgl1Ctor !== Object && inst.constructor === _realWebgl1Ctor) return true;
    if (_isWebGL2Like(inst)) return false;
    return typeof inst.getParameter === 'function' && typeof inst.drawArrays === 'function';
  };
  var _defineGlobalCtorShim = function (name, hasInstanceFn, ctorFn) {
    if (typeof g[name] !== 'undefined') return;
    var Shim = ctorFn || function () {};
    try {
      Object.defineProperty(Shim, 'name', { value: name, configurable: true });
    } catch (_) {}
    if (typeof Symbol !== 'undefined' && Symbol.hasInstance) {
      try {
        Object.defineProperty(Shim, Symbol.hasInstance, {
          value: hasInstanceFn,
          configurable: true,
          writable: true
        });
      } catch (_) {}
    }
    safeSet(g, name, Shim, true);
    if (typeof globalThis !== 'undefined' && globalThis !== g) safeSet(globalThis, name, Shim, true);
    if (typeof window !== 'undefined' && window !== g) safeSet(window, name, Shim, true);
  };
  var _isNamedGlObject = function (inst) {
    return !!inst && typeof inst === 'object' && typeof inst.name === 'number';
  };
  _defineGlobalCtorShim('WebGLRenderingContext', _isWebGL1Like);
  _defineGlobalCtorShim('WebGL2RenderingContext', _isWebGL2Like);
  _defineGlobalCtorShim('WebGLBuffer', _isNamedGlObject);
  _defineGlobalCtorShim('WebGLRenderbuffer', _isNamedGlObject);
  _defineGlobalCtorShim('WebGLTexture', _isNamedGlObject);
  _defineGlobalCtorShim('WebGLFramebuffer', _isNamedGlObject);
  _defineGlobalCtorShim('WebGLProgram', _isNamedGlObject);
  _defineGlobalCtorShim('WebGLShader', _isNamedGlObject);
  _defineGlobalCtorShim('WebGLUniformLocation', function (inst) { return !!inst && typeof inst === 'object'; });
  _defineGlobalCtorShim('WebGLVertexArrayObject', _isNamedGlObject);
  _defineGlobalCtorShim('HTMLCanvasElement', function (inst) {
    return !!inst && typeof inst === 'object' && typeof inst.getContext === 'function' && typeof inst.width === 'number' && typeof inst.height === 'number';
  });
  _defineGlobalCtorShim('OffscreenCanvas', function (inst) {
    return !!inst && typeof inst === 'object' && typeof inst.getContext === 'function';
  }, function (w, h) {
    if (sdk && typeof sdk.createOffscreenCanvas === 'function') {
      try { return sdk.createOffscreenCanvas({ type: '2d', width: w || 1, height: h || 1 }); } catch (_) {}
    }
    return { width: w || 1, height: h || 1, getContext: function () { return null; } };
  });

  var _fboCacheWrappedSet = typeof WeakSet === 'function' ? new WeakSet() : null;
  var _wrappedCanvases = typeof WeakSet === 'function' ? new WeakSet() : null;

  function _tryDefineGlMethod(obj, name, fn) {
    var desc = null;
    var hadOwn = false;
    try {
      desc = Object.getOwnPropertyDescriptor(obj, name);
      hadOwn = Boolean(desc);
    } catch (_) {
      return { ok: false, hadOwn: false, prevDesc: null };
    }
    if (desc) {
      if (desc.writable) {
        try {
          obj[name] = fn;
          if (obj[name] === fn) return { ok: true, hadOwn: true, prevDesc: desc };
        } catch (_) {}
      }
      if (desc.configurable) {
        try {
          Object.defineProperty(obj, name, {
            value: fn,
            writable: true,
            configurable: true,
            enumerable: desc.enumerable
          });
          if (obj[name] === fn) return { ok: true, hadOwn: true, prevDesc: desc };
        } catch (_) {}
      }
      return { ok: false, hadOwn: true, prevDesc: desc };
    }
    try {
      if (!Object.isExtensible(obj)) return { ok: false, hadOwn: false, prevDesc: null };
    } catch (_) {}
    try {
      Object.defineProperty(obj, name, {
        value: fn,
        writable: true,
        configurable: true,
        enumerable: false
      });
      if (obj[name] === fn) return { ok: true, hadOwn: false, prevDesc: null };
    } catch (_) {}
    try {
      obj[name] = fn;
      if (obj[name] === fn) return { ok: true, hadOwn: false, prevDesc: null };
    } catch (_) {}
    return { ok: false, hadOwn: false, prevDesc: null };
  }

  function _restoreGlMethod(obj, name, state) {
    if (!state || !state.ok) return;
    try {
      if (state.hadOwn && state.prevDesc) {
        Object.defineProperty(obj, name, state.prevDesc);
      } else {
        delete obj[name];
      }
    } catch (_) {}
  }

  function _wrapCanvasGlFramebufferCache(gl) {
    if (!gl || typeof gl !== 'object') return false;
    try {
      if (_fboCacheWrappedSet && _fboCacheWrappedSet.has(gl)) return true;
      if (gl.__esFboCacheWrapped) return true;
    } catch (_) {
      return false;
    }
    // Never mutate frozen / non-extensible native WebGL2 host objects.
    try {
      if (typeof Object.isExtensible === 'function' && !Object.isExtensible(gl)) {
        if (_fboCacheWrappedSet) { try { _fboCacheWrappedSet.add(gl); } catch (_) {} }
        return false;
      }
    } catch (_) {
      return false;
    }
    var origBindFramebuffer = null;
    var origGetParameter = null;
    var origDeleteFramebuffer = null;
    try {
      origBindFramebuffer = gl.bindFramebuffer;
      origGetParameter = gl.getParameter;
      if (typeof gl.deleteFramebuffer === 'function') origDeleteFramebuffer = gl.deleteFramebuffer;
    } catch (_) {
      return false;
    }
    if (typeof origBindFramebuffer !== 'function' || typeof origGetParameter !== 'function') return false;

    var GL_FRAMEBUFFER = 0x8D40;
    var GL_READ_FRAMEBUFFER = 0x8CA8;
    var GL_DRAW_FRAMEBUFFER = 0x8CA9;
    var GL_FRAMEBUFFER_BINDING = 0x8CA6; // 36006 (alias of DRAW_FRAMEBUFFER_BINDING)
    var GL_READ_FRAMEBUFFER_BINDING = 0x8CAA; // 36010
    var cachedDrawFbo = null;
    var cachedReadFbo = null;
    var nativeFbQueryBroken = false;

    var wrappedBind = function (target, fb) {
      var normFb = fb ? fb : null;
      if (target === GL_FRAMEBUFFER) {
        cachedDrawFbo = normFb;
        cachedReadFbo = normFb;
      } else if (target === GL_DRAW_FRAMEBUFFER) {
        cachedDrawFbo = normFb;
      } else if (target === GL_READ_FRAMEBUFFER) {
        cachedReadFbo = normFb;
      }
      var self = (this && typeof this === 'object') ? this : gl;
      return origBindFramebuffer.call(self, target, fb);
    };
    var wrappedGetParam = function (pname) {
      var self = (this && typeof this === 'object') ? this : gl;
      if (pname === GL_FRAMEBUFFER_BINDING || pname === GL_READ_FRAMEBUFFER_BINDING) {
        var cached = (pname === GL_READ_FRAMEBUFFER_BINDING) ? cachedReadFbo : cachedDrawFbo;
        if (nativeFbQueryBroken) return cached;
        try {
          var res = origGetParameter.call(self, pname);
          if (typeof res === 'undefined') {
            nativeFbQueryBroken = true;
            return cached;
          }
          return res;
        } catch (_) {
          nativeFbQueryBroken = true;
          return cached;
        }
      }
      return origGetParameter.call(self, pname);
    };
    var wrappedDelete = origDeleteFramebuffer ? function (fb) {
      if (fb && fb === cachedDrawFbo) cachedDrawFbo = null;
      if (fb && fb === cachedReadFbo) cachedReadFbo = null;
      var self = (this && typeof this === 'object') ? this : gl;
      return origDeleteFramebuffer.call(self, fb);
    } : null;

    var bindState = _tryDefineGlMethod(gl, 'bindFramebuffer', wrappedBind);
    if (!bindState.ok) {
      if (_fboCacheWrappedSet) { try { _fboCacheWrappedSet.add(gl); } catch (_) {} }
      return false;
    }
    var getParamState = _tryDefineGlMethod(gl, 'getParameter', wrappedGetParam);
    if (!getParamState.ok) {
      _restoreGlMethod(gl, 'bindFramebuffer', bindState);
      if (_fboCacheWrappedSet) { try { _fboCacheWrappedSet.add(gl); } catch (_) {} }
      return false;
    }
    if (wrappedDelete) {
      // Optional best-effort wrapper; never roll back bind/getParameter if deleteFramebuffer is read-only.
      _tryDefineGlMethod(gl, 'deleteFramebuffer', wrappedDelete);
    }
    if (_fboCacheWrappedSet) { try { _fboCacheWrappedSet.add(gl); } catch (_) {} }
    try {
      Object.defineProperty(gl, '__esFboCacheWrapped', { value: true, writable: false, configurable: true, enumerable: false });
    } catch (_) {
      try { gl.__esFboCacheWrapped = true; } catch (__) {}
    }
    return true;
  }

  function _wrapCanvasGetContext(c) {
    if (!c || typeof c.getContext !== 'function') return;
    try {
      if (_wrappedCanvases && _wrappedCanvases.has(c)) return;
      if (c.__esGetContextWrapped) return;
    } catch (_) {
      return;
    }
    var origGetContext = c.getContext;
    var _cachedGl = { webgl2: null, webgl: null };
    var _glDiagLogged = Object.create(null);
    var _glCallCounts = Object.create(null);
    var _readContextLost = function (ctx) {
      if (!ctx || typeof ctx !== 'object') return true;
      if (typeof ctx.isContextLost === 'function') {
        try { return ctx.isContextLost() === true; } catch (_) { return 'err'; }
      }
      return false;
    };
    var _isContextAlive = function (ctx) {
      if (!ctx || typeof ctx !== 'object') return false;
      // Treat unknown / throwing isContextLost() as alive so we never drop a valid ctx.
      return _readContextLost(ctx) !== true;
    };
    var wrapped = function (type, attrs) {
      var t = String(type || '').toLowerCase();
      var isGlReq = (t === 'webgl2' || t === 'webgl' || t === 'experimental-webgl');
      var callNum = 0;
      if (isGlReq) {
        callNum = (_glCallCounts[t] || 0) + 1;
        _glCallCounts[t] = callNum;
      }
      var target = (this && typeof this.getContext === 'function') ? this : c;
      var cachedSlot = t === 'webgl2' ? _cachedGl.webgl2 : ((t === 'webgl' || t === 'experimental-webgl') ? _cachedGl.webgl : null);
      var gl = null;
      var usedCached = false;
      var rawSame = false;
      var rawErr = '';
      try {
        gl = origGetContext.call(target, type, attrs);
      } catch (err) {
        rawErr = err && err.message ? String(err.message) : 'throw';
        if (isGlReq && _isContextAlive(cachedSlot)) {
          gl = cachedSlot;
          usedCached = true;
        } else {
          if (isGlReq && callNum >= 2 && callNum <= 3 && typeof console !== 'undefined' && console.log) {
            console.log('[ES-GL-2] req=' + t + ' call=' + callNum + ' ok=false cached=false err=' + rawErr);
          }
          throw err;
        }
      }
      if (!gl && isGlReq && _isContextAlive(cachedSlot)) {
        gl = cachedSlot;
        usedCached = true;
      } else if (gl && cachedSlot && gl === cachedSlot) {
        rawSame = true;
      }
      if (gl && typeof gl === 'object') {
        if (isGlReq) {
          try { _wrapCanvasGlFramebufferCache(gl); } catch (_) {}
        }
        if (t === 'webgl2') {
          _cachedGl.webgl2 = gl;
          if (_webgl2CtxSet) {
            try { _webgl2CtxSet.add(gl); } catch (_) {}
          }
          try {
            if (!_realWebgl2Ctor && gl.constructor && gl.constructor !== Object) {
              _realWebgl2Ctor = gl.constructor;
            }
          } catch (_) {}
        } else if (t === 'webgl' || t === 'experimental-webgl') {
          _cachedGl.webgl = gl;
          if (_webgl1CtxSet) {
            try { _webgl1CtxSet.add(gl); } catch (_) {}
          }
          try {
            if (!_realWebgl1Ctor && gl.constructor && gl.constructor !== Object) {
              _realWebgl1Ctor = gl.constructor;
            }
          } catch (_) {}
        }
      }
      if (isGlReq && !_glDiagLogged[t]) {
        _glDiagLogged[t] = true;
        var ver = '';
        var glsl = '';
        if (gl && typeof gl.getParameter === 'function') {
          try { ver = String(gl.getParameter(gl.VERSION || 0x1F02) || ''); } catch (_) {}
          try { glsl = String(gl.getParameter(gl.SHADING_LANGUAGE_VERSION || 0x8B8C) || ''); } catch (_) {}
        }
        if (typeof console !== 'undefined' && console.log) {
          console.log('[ES-GL] req=' + t + ' ok=' + Boolean(gl) + ' ver=' + ver + ' glsl=' + glsl);
        }
      } else if (isGlReq && callNum >= 2 && callNum <= 3) {
        var lostState = gl ? _readContextLost(gl) : 'none';
        if (typeof console !== 'undefined' && console.log) {
          console.log(
            '[ES-GL-2] req=' + t
            + ' call=' + callNum
            + ' ok=' + Boolean(gl)
            + ' cached=' + usedCached
            + ' same=' + (usedCached || rawSame)
            + ' lost=' + lostState
            + (rawErr ? (' err=' + rawErr) : '')
          );
        }
      }
      return gl;
    };
    if (_wrappedCanvases) { try { _wrappedCanvases.add(c); } catch (_) {} }
    try {
      Object.defineProperty(c, 'getContext', { value: wrapped, writable: true, configurable: true });
      Object.defineProperty(c, '__esGetContextWrapped', { value: true, writable: false, configurable: true, enumerable: false });
    } catch (_) {
      try { c.getContext = wrapped; c.__esGetContextWrapped = true; } catch (__) {}
    }
  }

  // 3. Minimal pure-JS event target mixin (Map-backed, avoids cross-context EventTarget checks)
  function createEventTarget() {
    var listeners = new Map();
    return {
      addEventListener: function (type, fn) {
        if (typeof fn !== 'function') return;
        var key = String(type);
        var list = listeners.get(key);
        if (!list) {
          list = [];
          listeners.set(key, list);
        }
        if (list.indexOf(fn) === -1) list.push(fn);
      },
      removeEventListener: function (type, fn) {
        var key = String(type);
        var list = listeners.get(key);
        if (!list) return;
        var idx = list.indexOf(fn);
        if (idx >= 0) list.splice(idx, 1);
      },
      dispatchEvent: function (evt) {
        if (!evt || !evt.type) return true;
        var list = listeners.get(String(evt.type));
        if (!list || list.length === 0) return true;
        if (typeof evt.preventDefault !== 'function') {
          try { Object.defineProperty(evt, 'preventDefault', { value: function () {}, configurable: true, writable: true }); } catch (_) {}
        }
        if (typeof evt.stopPropagation !== 'function') {
          try { Object.defineProperty(evt, 'stopPropagation', { value: function () {}, configurable: true, writable: true }); } catch (_) {}
        }
        if (!evt.target) {
          try { Object.defineProperty(evt, 'target', { value: this, configurable: true, enumerable: true }); } catch (_) {}
        }
        try { Object.defineProperty(evt, 'currentTarget', { value: this, configurable: true, enumerable: true }); } catch (_) {}
        var copy = list.slice();
        for (var i = 0; i < copy.length; i++) {
          try { copy[i].call(this, evt); } catch (err) {
            if (typeof console !== 'undefined' && console.warn) console.warn('[weapp_adapter] listener error for', evt.type, err);
          }
        }
        return true;
      }
    };
  }

  function forceEventTarget(obj, et) {
    var origAdd = (obj && typeof obj.addEventListener === 'function') ? obj.addEventListener.bind(obj) : null;
    var origRemove = (obj && typeof obj.removeEventListener === 'function') ? obj.removeEventListener.bind(obj) : null;
    var passthroughTypes = { webglcontextlost: true, webglcontextrestored: true };
    var wrappedAdd = function (type, fn, opts) {
      var key = String(type);
      if (passthroughTypes[key] && origAdd) {
        try { origAdd(type, fn, opts); } catch (_) {}
      }
      return et.addEventListener.call(this, type, fn, opts);
    };
    var wrappedRemove = function (type, fn, opts) {
      var key = String(type);
      if (passthroughTypes[key] && origRemove) {
        try { origRemove(type, fn, opts); } catch (_) {}
      }
      return et.removeEventListener.call(this, type, fn, opts);
    };
    var pairs = [
      ['addEventListener', wrappedAdd],
      ['removeEventListener', wrappedRemove],
      ['dispatchEvent', et.dispatchEvent]
    ];
    for (var i = 0; i < pairs.length; i++) {
      var name = pairs[i][0];
      var fn = pairs[i][1];
      try {
        Object.defineProperty(obj, name, {
          value: fn,
          writable: true,
          configurable: true,
          enumerable: false
        });
      } catch (_) {
        try { obj[name] = fn; } catch (__) {}
      }
    }
  }

  function clampDpr(raw) {
    var d = Number(raw);
    if (!isFinite(d) || d <= 0) return 1;
    return Math.min(d, 2);
  }
  // 4. Viewport & SafeArea info
  var sysInfo = { windowWidth: 1280, windowHeight: 720, screenWidth: 1280, screenHeight: 720, pixelRatio: 1, rawPixelRatio: 1, platform: 'devtools' };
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
  function updateSafeArea(overrideW, overrideH) {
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
      sysInfo.windowWidth = overrideW || winInfo.windowWidth || winInfo.screenWidth || sysInfo.windowWidth;
      sysInfo.windowHeight = overrideH || winInfo.windowHeight || winInfo.screenHeight || sysInfo.windowHeight;
      sysInfo.screenWidth = overrideW || winInfo.screenWidth || sysInfo.windowWidth;
      sysInfo.screenHeight = overrideH || winInfo.screenHeight || sysInfo.windowHeight;
      sysInfo.rawPixelRatio = winInfo.pixelRatio || sysInfo.rawPixelRatio || 1;
      sysInfo.pixelRatio = clampDpr(sysInfo.rawPixelRatio);
      sysInfo.platform = winInfo.platform || sysInfo.platform;
    } else if (overrideW && overrideH) {
      sysInfo.windowWidth = overrideW;
      sysInfo.windowHeight = overrideH;
    }
    if (runtimeSdk) {
      var safeInfo = Object.assign({}, winInfo || sysInfo, { windowWidth: sysInfo.windowWidth, windowHeight: sysInfo.windowHeight });
      var safe = computeSafeArea(safeInfo, menuRect);
      safeSet(g, '__esSafeArea', safe, false);
      if (typeof globalThis !== 'undefined' && globalThis !== g) safeSet(globalThis, '__esSafeArea', safe, false);
      if (typeof GameGlobal !== 'undefined' && GameGlobal !== g) safeSet(GameGlobal, '__esSafeArea', safe, false);
      if (typeof window !== 'undefined' && window !== g) safeSet(window, '__esSafeArea', safe, false);
      var mod = g.Module || (typeof globalThis !== 'undefined' && globalThis.Module) || null;
      if (mod && typeof mod._esSetSafeArea === 'function') {
        try {
          mod._esSetSafeArea(
            safe.windowWidth || 0,
            safe.windowHeight || 0,
            safe.safeLeft || 0,
            safe.safeRight || 0,
            safe.safeTop || 0,
            safe.safeBottom || 0,
            safe.capsuleAvoidTop || 0
          );
        } catch (_) {}
      }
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
  // Calibrate performance.now() strictly to monotonic milliseconds (ms) starting at 0.
  // Android WeChat wx.getPerformance().now() returns microseconds (us), which otherwise
  // inflates [ES-BootPerf] by 1000x and pushes main.cpp's 60Hz accumulator to run 2x-4x speed.
  (function initCalibratedClock() {
    var rawPerf = null;
    var hasNativePerf = false;
    if (sdk && typeof sdk.getPerformance === 'function') {
      try {
        var wp = sdk.getPerformance();
        if (wp && typeof wp.now === 'function') {
          rawPerf = wp;
          hasNativePerf = true;
        }
      } catch (_) {}
    }
    if (!rawPerf && typeof g.performance !== 'undefined' && g.performance && typeof g.performance.now === 'function') {
      rawPerf = g.performance;
      hasNativePerf = true;
    }

    var dateOrigin = Date.now();
    var lastDate = dateOrigin;
    var lastOut = 0;
    var clockSrc = 'date';
    var scale = 1;
    var perfOrigin = 0;
    var anchorPerf = 0;
    var anchorDate = dateOrigin;
    var calibrated = false;
    var useDateFallback = !hasNativePerf;

    function readRawPerf() {
      try {
        var v = Number(rawPerf.now());
        return (isFinite(v) && v >= 0) ? v : NaN;
      } catch (_) {
        return NaN;
      }
    }

    if (hasNativePerf) {
      var p0 = readRawPerf();
      if (!isFinite(p0)) {
        useDateFallback = true;
        clockSrc = 'date';
      } else {
        anchorPerf = p0;
        anchorDate = dateOrigin;
        var ratioAbs = dateOrigin > 0 ? (p0 / dateOrigin) : 0;
        if (ratioAbs >= 500 && ratioAbs <= 2000) {
          // Absolute epoch-scale microseconds (e.g. ~1.79e15)
          clockSrc = 'perf_us';
          scale = 0.001;
          calibrated = true;
        } else if (ratioAbs >= 0.5 && ratioAbs <= 2.0) {
          // Absolute epoch-scale milliseconds (e.g. ~1.79e12)
          clockSrc = 'perf_ms';
          scale = 1;
          calibrated = true;
        } else if (sdk && String(sysInfo.platform || '').toLowerCase() === 'android') {
          // WeChat Android API officially returns microseconds; verify dynamically against Date.now().
          clockSrc = 'perf_us';
          scale = 0.001;
          calibrated = false;
        } else {
          // Default to ms for iOS/DevTools, still dynamically verified once >=20ms passes.
          clockSrc = 'perf_ms';
          scale = 1;
          calibrated = false;
        }
        perfOrigin = p0;
      }
    }

    function readDateMono() {
      var d = Date.now();
      if (d < lastDate) d = lastDate;
      else lastDate = d;
      var out = d - dateOrigin;
      if (out < lastOut) out = lastOut;
      lastOut = out;
      return out;
    }

    var calibratedNow = function () {
      if (useDateFallback) return readDateMono();
      var p = readRawPerf();
      if (!isFinite(p)) {
        useDateFallback = true;
        clockSrc = 'date';
        return readDateMono();
      }
      var d = Date.now();
      var dd = d - anchorDate;
      var dp = p - anchorPerf;
      if (!calibrated && dd >= 20) {
        var r = dp / dd;
        var newScale = scale;
        var newSrc = clockSrc;
        if (r >= 500 && r <= 2000) {
          newScale = 0.001;
          newSrc = 'perf_us';
          calibrated = true;
        } else if (r >= 0.5 && r <= 2.0) {
          newScale = 1;
          newSrc = 'perf_ms';
          calibrated = true;
        } else if (dd >= 100 && (r < 0.2 || r > 5.0)) {
          useDateFallback = true;
          clockSrc = 'date';
          if (g.__esClockInfo) { g.__esClockInfo.src = clockSrc; g.__esClockInfo.scale = 1; }
          return readDateMono();
        }
        if (newScale !== scale) {
          // Rebase offset seamlessly so output remains monotonic across calibration switch.
          perfOrigin = p - (lastOut / newScale);
          scale = newScale;
          clockSrc = newSrc;
          if (g.__esClockInfo) { g.__esClockInfo.src = clockSrc; g.__esClockInfo.scale = scale; }
        } else {
          clockSrc = newSrc;
        }
      }
      var val = (p - perfOrigin) * scale;
      if (!isFinite(val) || val < 0) {
        useDateFallback = true;
        clockSrc = 'date';
        return readDateMono();
      }
      if (calibrated && dd >= 500 && Math.abs(val - (d - dateOrigin)) > Math.max(5000, dd * 3)) {
        // Guard against runaway/broken native clock drifting wildly from wall time.
        useDateFallback = true;
        clockSrc = 'date';
        if (g.__esClockInfo) { g.__esClockInfo.src = clockSrc; g.__esClockInfo.scale = 1; }
        return readDateMono();
      }
      if (val < lastOut) val = lastOut;
      else lastOut = val;
      return val;
    };

    var sampleMs = Number(calibratedNow().toFixed(2));
    var perfShim = { now: calibratedNow };
    if (rawPerf && typeof rawPerf.createBuffer === 'function') {
      try { perfShim.createBuffer = rawPerf.createBuffer.bind(rawPerf); } catch (_) {}
    }
    safeSet(g, '__esClockInfo', { src: clockSrc, scale: scale, sample: sampleMs }, false);
    safeSet(g, 'performance', perfShim, false);
    if (typeof globalThis !== 'undefined' && globalThis !== g) safeSet(globalThis, 'performance', perfShim, false);
    if (typeof window !== 'undefined' && window !== g) safeSet(window, 'performance', perfShim, false);
    if (typeof console !== 'undefined' && console.log) {
      console.log('[ES-Clock] src=' + clockSrc + ' sample=' + sampleMs + 'ms');
    }
  })();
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
  forceEventTarget(g, winEvents);

  function patchCanvas(c, isMain) {
    if (!c) return c;
    _wrapCanvasGetContext(c);
    var et = createEventTarget();
    if (isMain) {
      // Completely hijack mainCanvas event methods with a pure-JS registry so
      // cross-context Event instances never hit native HTMLCanvasElement.dispatchEvent
      // (fixes Mac 21-inch TypeError: parameter 1 is not of type 'Event') and avoid
      // conflicting with desktop simulator native DOM mouse events.
      forceEventTarget(c, et);
    } else {
      if (typeof c.addEventListener !== 'function') c.addEventListener = et.addEventListener;
      if (typeof c.removeEventListener !== 'function') c.removeEventListener = et.removeEventListener;
      if (typeof c.dispatchEvent !== 'function') c.dispatchEvent = et.dispatchEvent;
    }
    if (typeof c.focus !== 'function') c.focus = function () {};
    if (typeof c.blur !== 'function') c.blur = function () {};
    if (typeof c.setAttribute !== 'function') c.setAttribute = function () {};
    if (isMain) {
      c.getBoundingClientRect = function () {
        var w = sysInfo.windowWidth;
        var h = sysInfo.windowHeight;
        return { x: 0, y: 0, left: 0, top: 0, right: w, bottom: h, width: w, height: h };
      };
    } else if (typeof c.getBoundingClientRect !== 'function') {
      c.getBoundingClientRect = function () {
        var w = c.width || 0;
        var h = c.height || 0;
        return { x: 0, y: 0, left: 0, top: 0, right: w, bottom: h, width: w, height: h };
      };
    }
    if (!c.style) c.style = {};
    if (isMain) {
      safeSet(c, 'id', 'canvas', true);
      safeSet(c, 'clientWidth', sysInfo.windowWidth, false);
      safeSet(c, 'clientHeight', sysInfo.windowHeight, false);
      var targetW = Math.round(sysInfo.windowWidth * sysInfo.pixelRatio);
      var targetH = Math.round(sysInfo.windowHeight * sysInfo.pixelRatio);
      if (targetW > 0 && targetH > 0) {
        c.width = targetW;
        c.height = targetH;
      }
      if (typeof console !== 'undefined' && console.log) {
        console.log('[weapp_adapter] DPR raw=' + sysInfo.rawPixelRatio + ' effective=' + sysInfo.pixelRatio + ' canvas=' + c.width + 'x' + c.height + ' logical=' + sysInfo.windowWidth + 'x' + sysInfo.windowHeight);
      }
      // Guard against silent black screen on iOS WebGL context loss/restore.
      g.__esWebglContextLostCount = g.__esWebglContextLostCount || 0;
      g.__esWebglContextRestoredCount = g.__esWebglContextRestoredCount || 0;
      c.addEventListener('webglcontextlost', function (e) {
        if (e && typeof e.preventDefault === 'function') e.preventDefault();
        g.__esWebglContextLostCount += 1;
        g.__esWebglContextLost = true;
        if (typeof console !== 'undefined' && console.warn) {
          console.warn('[ES-WebGL] webglcontextlost count=' + g.__esWebglContextLostCount);
        }
        var mod = g.Module || (typeof globalThis !== 'undefined' && globalThis.Module) || null;
        if (mod && typeof mod.pauseMainLoop === 'function') {
          try { mod.pauseMainLoop(); } catch (_) {}
        }
      }, false);
      c.addEventListener('webglcontextrestored', function () {
        g.__esWebglContextRestoredCount += 1;
        g.__esWebglContextLost = false;
        if (typeof console !== 'undefined' && console.log) {
          console.log('[ES-WebGL] webglcontextrestored count=' + g.__esWebglContextRestoredCount);
        }
        var mod = g.Module || (typeof globalThis !== 'undefined' && globalThis.Module) || null;
        if (mod && typeof mod.resumeMainLoop === 'function') {
          try { mod.resumeMainLoop(); } catch (_) {}
        }
      }, false);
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
    var canvasUsesDpr = (sysInfo.pixelRatio > 1.05 && c.width >= Math.round(sysInfo.windowWidth * sysInfo.pixelRatio * 0.95));
    var activeTouches = Object.create(null);
    var normalizeTouches = function (list) {
      if (!list || !list.length) return [];
      var out = [];
      for (var i = 0; i < list.length; i++) {
        var t = list[i] || {};
        var rawId = (typeof t.identifier === 'number' && isFinite(t.identifier)) ? Math.floor(t.identifier) : i;
        var id = rawId >= 0 ? (rawId & 0x7fffffff) : (Math.abs(rawId) & 0x7fffffff);
        var cx = (typeof t.clientX === 'number' && isFinite(t.clientX)) ? t.clientX : ((typeof t.x === 'number' && isFinite(t.x)) ? t.x : 0);
        var cy = (typeof t.clientY === 'number' && isFinite(t.clientY)) ? t.clientY : ((typeof t.y === 'number' && isFinite(t.y)) ? t.y : 0);
        var px = (typeof t.pageX === 'number' && isFinite(t.pageX)) ? t.pageX : cx;
        var py = (typeof t.pageY === 'number' && isFinite(t.pageY)) ? t.pageY : cy;
        var sx = (typeof t.screenX === 'number' && isFinite(t.screenX)) ? t.screenX : cx;
        var sy = (typeof t.screenY === 'number' && isFinite(t.screenY)) ? t.screenY : cy;
        out.push({
          identifier: id,
          clientX: cx,
          clientY: cy,
          pageX: px,
          pageY: py,
          screenX: sx,
          screenY: sy,
          force: (typeof t.force === 'number' && isFinite(t.force)) ? t.force : 1,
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
          evt = { type: type, preventDefault: function () {}, stopPropagation: function () {} };
        }
      } else {
        evt = { type: type, preventDefault: function () {}, stopPropagation: function () {} };
      }
      if (target) {
        try { Object.defineProperty(evt, 'target', { value: target, configurable: true, enumerable: true }); } catch (_) {}
        try { Object.defineProperty(evt, 'currentTarget', { value: target, configurable: true, enumerable: true }); } catch (_) {}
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
    var cancelAllActiveTouches = function () {
      var ids = Object.keys(activeTouches);
      if (!ids.length) return;
      var canceled = [];
      for (var i = 0; i < ids.length; i++) {
        canceled.push(activeTouches[ids[i]]);
        delete activeTouches[ids[i]];
      }
      var evt = makeDomEvent('touchcancel', c, {
        touches: [],
        targetTouches: [],
        changedTouches: canceled,
        timeStamp: Date.now()
      });
      try { c.dispatchEvent(evt); } catch (_) {}
    };
    safeSet(g, '__esCancelActiveTouches', cancelAllActiveTouches, false);
    var bindTouch = function (wxFn, domType) {
      if (typeof sdk[wxFn] !== 'function') return;
      sdk[wxFn](function (e) {
        if (domType === 'touchstart' && typeof g.__esUnlockAudio === 'function') {
          try { g.__esUnlockAudio(); } catch (_) {}
        }
        var rawTouches = normalizeTouches(e && e.touches);
        var rawChanged = normalizeTouches(e && e.changedTouches);
        var isEnd = (domType === 'touchend' || domType === 'touchcancel');
        var touches = [];
        var changed = [];
        if (isEnd) {
          var endedIds = Object.create(null);
          for (var i = 0; i < rawChanged.length; i++) {
            endedIds[rawChanged[i].identifier] = true;
            changed.push(rawChanged[i]);
            delete activeTouches[rawChanged[i].identifier];
          }
          // Strictly exclude ended fingers from remaining touches to prevent stuck SDL2 fingers.
          for (var j = 0; j < rawTouches.length; j++) {
            if (!endedIds[rawTouches[j].identifier]) {
              touches.push(rawTouches[j]);
              activeTouches[rawTouches[j].identifier] = rawTouches[j];
            }
          }
          if (!changed.length) {
            // Defensive: if SDK omitted changedTouches, release any active touch not in remaining touches.
            var remainingIds = Object.create(null);
            for (var r = 0; r < touches.length; r++) remainingIds[touches[r].identifier] = true;
            var prevIds = Object.keys(activeTouches);
            for (var p = 0; p < prevIds.length; p++) {
              if (!remainingIds[prevIds[p]]) {
                changed.push(activeTouches[prevIds[p]]);
                delete activeTouches[prevIds[p]];
              }
            }
          }
        } else {
          for (var k = 0; k < rawTouches.length; k++) {
            touches.push(rawTouches[k]);
            activeTouches[rawTouches[k].identifier] = rawTouches[k];
          }
          for (var m = 0; m < rawChanged.length; m++) {
            changed.push(rawChanged[m]);
            activeTouches[rawChanged[m].identifier] = rawChanged[m];
          }
          if (!changed.length) changed = touches.slice();
        }
        var evt = makeDomEvent(domType, c, {
          touches: touches,
          targetTouches: touches.slice(),
          changedTouches: changed,
          timeStamp: (e && e.timeStamp) || Date.now()
        });
        try {
          c.dispatchEvent(evt);
        } catch (err) {
          if (typeof console !== 'undefined' && console.warn) console.warn('[weapp_adapter] touch dispatch error:', domType, err);
        }
      });
    };
    bindTouch('onTouchStart', 'touchstart');
    bindTouch('onTouchMove', 'touchmove');
    bindTouch('onTouchEnd', 'touchend');
    bindTouch('onTouchCancel', 'touchcancel');
    if (typeof sdk.onHide === 'function') {
      sdk.onHide(cancelAllActiveTouches);
    }
    if (typeof sdk.onShow === 'function') {
      sdk.onShow(function () {
        updateSafeArea();
      });
    }
    if (typeof sdk.onDeviceOrientationChange === 'function') {
      var orientationTimer = null;
      sdk.onDeviceOrientationChange(function () {
        if (orientationTimer !== null) clearTimeout(orientationTimer);
        orientationTimer = setTimeout(function () {
          orientationTimer = null;
          updateSafeArea();
        }, 80);
      });
    }
    if (typeof sdk.onWindowResize === 'function') {
      sdk.onWindowResize(function (res) {
        var sizeObj = (res && res.size) ? res.size : res;
        var w = (sizeObj && sizeObj.windowWidth) || sysInfo.windowWidth;
        var h = (sizeObj && sizeObj.windowHeight) || sysInfo.windowHeight;
        if (!w || !h || w <= 0 || h <= 0) return;
        sysInfo.windowWidth = w;
        sysInfo.windowHeight = h;
        var dpr = clampDpr(sysInfo.pixelRatio || 1);
        cancelAllActiveTouches();
        safeSet(g, 'innerWidth', w, false);
        safeSet(g, 'innerHeight', h, false);
        safeSet(g, 'outerWidth', w, false);
        safeSet(g, 'outerHeight', h, false);
        safeSet(g, 'devicePixelRatio', dpr, false);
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
        if (canvasUsesDpr) {
          c.width = Math.round(w * dpr);
          c.height = Math.round(h * dpr);
        } else {
          c.width = w;
          c.height = h;
        }
        updateSafeArea(w, h);
        try {
          g.dispatchEvent(makeDomEvent('resize', g, null));
        } catch (err) {
          if (typeof console !== 'undefined' && console.warn) console.warn('[weapp_adapter] resize dispatch error:', err);
        }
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
    forceEventTarget(g.document, docFallbackEvents);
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
