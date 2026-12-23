// Entry point for WeChat (wx) / Douyin (tt) minigame runtime.
// Strictly keeps main package <= 2 MB: adapter + loader + bridges + .wasm.br.
require("./js/weapp_adapter.js");

const bridge = require("./js/platform_bridge.js");

const CONFIG = {
  wasmPath: "wasm/endless-sky-web.wasm.br",
  wasmSha8: "",
  cdnBaseUrl: "https://cdn.example.com/endless-sky",
  coreTarUrl: "https://cdn.example.com/endless-sky/core.tar",
  starterTarUrl: "https://cdn.example.com/endless-sky/starter.tar",
  assetIndexUrl: "https://cdn.example.com/endless-sky/asset_index.json",
  // Exact uncompressed archive sizes (matches wx.downloadFile totalBytesWritten after transparent br/gz decode).
  coreTarExpectedBytes: 0,
  starterTarExpectedBytes: 0,
  // Reference compressed transfer sizes (Brotli) for diagnostics.
  coreTarTransferBytes: 0,
  starterTarTransferBytes: 0,
  // LRU cache cap: Douyin 180 MB / WeChat 512 MB
  maxCacheBytes: bridge.platform === "douyin" ? 180 * 1024 * 1024 : 512 * 1024 * 1024,
  adUnitIds: {},
};

const api = bridge.createBridge(CONFIG);
const g = typeof globalThis !== "undefined" ? globalThis : (typeof GameGlobal !== "undefined" ? GameGlobal : {});
g.__esMinigameBridge = api;
g.__ES_CDN_BASE_URL = CONFIG.cdnBaseUrl;
g.__ES_CORE_TAR_URL = CONFIG.coreTarUrl;
g.__ES_STARTER_TAR_URL = CONFIG.starterTarUrl;
g.__ES_ASSET_INDEX_URL = CONFIG.assetIndexUrl;

// Wire WeChat UpdateManager so Android users never linger on stale cached wxapkg versions.
function setupUpdateManager() {
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  if (!sdk || typeof sdk.getUpdateManager !== "function") return;
  try {
    const um = sdk.getUpdateManager();
    if (!um) return;
    if (typeof um.onCheckForUpdate === "function") {
      um.onCheckForUpdate((res) => {
        if (res && res.hasUpdate) {
          console.log("[ES-Update] new minigame version detected");
        }
      });
    }
    if (typeof um.onUpdateReady === "function") {
      um.onUpdateReady(() => {
        console.log("[ES-Update] new version ready, prompting applyUpdate");
        if (typeof sdk.showModal === "function") {
          sdk.showModal({
            title: "发现新版本",
            content: "新版本已准备就绪，重启后立即生效。",
            showCancel: false,
            confirmText: "立即重启",
            success: (res) => {
              if (!res || res.confirm !== false) {
                try { um.applyUpdate(); } catch (_) {}
              }
            },
            fail: () => {
              try { um.applyUpdate(); } catch (_) {}
            },
          });
        } else {
          try { um.applyUpdate(); } catch (_) {}
        }
      });
    }
    if (typeof um.onUpdateFailed === "function") {
      um.onUpdateFailed(() => {
        console.warn("[ES-Update] failed to download new minigame version");
      });
    }
  } catch (_) {}
}

// Compute safe, clamped download progress under transparent Brotli/Gzip decompression
// where wx.downloadFile totalBytesWritten can exceed HTTP Content-Length totalBytesExpectedToWrite.
function computeDownloadByteProgress(writtenBytes, reportedExpectedBytes, configExpectedBytes) {
  const wRaw = Math.max(0, Number(writtenBytes) || 0);
  const rExp = Math.max(0, Number(reportedExpectedBytes) || 0);
  const cExp = Math.max(0, Number(configExpectedBytes) || 0);
  const denom = Math.max(cExp, rExp, wRaw, 1);
  const written = Math.min(wRaw, denom);
  // Cap download-stage fraction strictly below 1.0 (0.99) until archive finishes & unpacks.
  const frac = Math.min(0.99, written / denom);
  return { written, denom, frac };
}

// Single continuous monotonically increasing 0% -> 100% boot progress tracker.
function createBootProgressTracker(overlay, opts) {
  const options = opts || {};
  const needCore = options.needCore !== false;
  const needStarter = options.needStarter !== false;
  const coreExp = Math.max(1, Number(options.coreExpectedBytes) || (13 * 1024 * 1024));
  const starterExp = Math.max(1, Number(options.starterExpectedBytes) || (14 * 1024 * 1024));

  const coreState = { written: 0, denom: needCore ? coreExp : 0, active: needCore };
  const starterState = { written: 0, denom: needStarter ? starterExp : 0, active: needStarter };

  let lastPct = 0;
  let lastLabel = "";
  let lastDisplayWritten = 0;
  let lastDisplayDenom = Math.max(coreState.denom + starterState.denom, 1);

  const renderMono = (pct, msg, force, maxCap) => {
    const cap = typeof maxCap === "number" ? maxCap : 1.0;
    const clamped = Math.max(lastPct, Math.min(cap, Math.max(0, Number(pct) || 0)));
    lastPct = clamped;
    lastLabel = msg || lastLabel;
    if (overlay && typeof overlay.render === "function") {
      overlay.render(lastPct, lastLabel, Boolean(force));
    }
    return { pct: lastPct, text: lastLabel, written: lastDisplayWritten, denom: lastDisplayDenom };
  };

  function calcWeights() {
    const c = coreState.active ? coreState.denom : 0;
    const s = starterState.active ? starterState.denom : 0;
    const total = c + s;
    return { total, wCore: total > 0 ? (c / total) : 0, wStarter: total > 0 ? (s / total) : 0 };
  }

  function renderDownload(stage, p) {
    const state = stage === "core" ? coreState : starterState;
    const expCfg = stage === "core" ? coreExp : starterExp;
    const res = computeDownloadByteProgress(
      p && p.totalBytesWritten,
      p && p.totalBytesExpectedToWrite,
      Math.max(expCfg, state.denom)
    );
    state.denom = Math.max(state.denom, res.denom);
    state.written = Math.max(state.written, res.written);

    const weights = calcWeights();
    const dlStart = 0.04;
    const coreUnpackSpan = 0.03;
    const dlSpan = 0.68; // 0.04 -> 0.75 (with 0.03 core unpack between)
    const coreEnd = dlStart + dlSpan * weights.wCore;

    let rawPct;
    if (stage === "core") {
      rawPct = dlStart + (dlSpan * weights.wCore) * res.frac;
    } else {
      const sStart = coreEnd + coreUnpackSpan;
      const sEnd = 0.75;
      rawPct = sStart + Math.max(0, sEnd - sStart) * res.frac;
    }

    const totalDenom = Math.max(weights.total, coreState.written + starterState.written, 1);
    const totalWritten = Math.min(coreState.written + starterState.written, totalDenom);
    lastDisplayDenom = Math.max(lastDisplayDenom, totalDenom);
    lastDisplayWritten = Math.max(lastDisplayWritten, Math.min(totalWritten, lastDisplayDenom));

    const cappedPct = Math.max(lastPct, Math.min(0.99, rawPct));
    const dispPct = Math.min(99, Math.round(cappedPct * 100));
    const curMb = (Math.min(lastDisplayWritten, lastDisplayDenom) / (1024 * 1024)).toFixed(1);
    const totMb = (lastDisplayDenom / (1024 * 1024)).toFixed(1);
    const text = "正在准备星图资源 " + curMb + " / " + totMb + " MB (" + dispPct + "%)";
    return renderMono(cappedPct, text, false, 0.99);
  }

  function markStageDone(stage, msg, targetPct, force) {
    if (stage === "core" && coreState.active) {
      coreState.written = coreState.denom;
    } else if (stage === "starter" && starterState.active) {
      starterState.written = starterState.denom;
    }
    const pctNum = typeof targetPct === "number" ? targetPct : lastPct;
    const text = msg || ("正在装载星图与舰船资源 (" + Math.round(Math.max(lastPct, pctNum) * 100) + "%)");
    return renderMono(pctNum, text, force !== false, 1.0);
  }

  return {
    renderMono,
    renderDownload,
    markStageDone,
    getState: () => ({
      pct: lastPct,
      text: lastLabel,
      written: lastDisplayWritten,
      denom: lastDisplayDenom,
      coreEndPct: 0.04 + 0.68 * calcWeights().wCore,
    }),
  };
}

// Initialize cross-platform bridges in the unified global scope.
require("./js/cdn_loader.js");
require("./js/platform_input.js");
require("./js/audio_bridge.js");

const _now = () => (g.performance && typeof g.performance.now === "function") ? g.performance.now() : Date.now();

// Stage 2 fallback prefetch budget (used only when starter.tar is unavailable).
const PREFETCH_MAX_BYTES = 4.2 * 1024 * 1024;
const PREFETCH_CONCURRENCY = 5;
const STARTER_MARKER_KEY = "es_starter_unpacked_key_v1";

// Pure WebGL2 + offscreen-2D dark starship splash loader.
// NEVER calls mainCanvas.getContext('2d') — preserves mainCanvas strictly for WebGL2!
function createBootOverlay(mainCanvas) {
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  let gl = null;
  let prog = null;
  let vbo = null;
  let tex = null;
  let offscreen = null;
  let ctx2d = null;
  let disposed = false;
  let lastDrawMs = 0;

  // Deterministic subtle starfield seeds
  const stars = [];
  let seed = 133791;
  for (let i = 0; i < 64; i++) {
    seed = (seed * 1664525 + 1013904223) >>> 0;
    const x = (seed & 0xffff) / 65536;
    seed = (seed * 1664525 + 1013904223) >>> 0;
    const y = (seed & 0xffff) / 65536;
    seed = (seed * 1664525 + 1013904223) >>> 0;
    const a = 0.14 + ((seed & 0xff) / 255) * 0.42;
    stars.push({ x, y, r: (i % 7 === 0) ? 1.5 : 0.9, a });
  }

  function ensureGl() {
    if (disposed || !mainCanvas || typeof mainCanvas.getContext !== "function") return false;
    if (gl) return true;
    // Match exact Emscripten EGL/SDL2 WebGL2 attributes so the shared context is 100% compatible.
    // NEVER fall back to getContext("webgl") here — that would lock mainCanvas to WebGL1 before SDL2 runs.
    const attrs = { alpha: false, depth: false, stencil: false, antialias: false };
    try {
      gl = mainCanvas.getContext("webgl2", attrs);
    } catch (_) {
      return false;
    }
    if (!gl || typeof gl.createShader !== "function") {
      gl = null;
      return false;
    }
    try {
      const vsSrc = "attribute vec2 aPos;varying vec2 vUv;void main(){vUv=vec2(aPos.x*0.5+0.5,0.5-aPos.y*0.5);gl_Position=vec4(aPos,0.0,1.0);}";
      const fsSrc = "precision mediump float;varying vec2 vUv;uniform sampler2D uTex;void main(){gl_FragColor=texture2D(uTex,vUv);}";
      const vs = gl.createShader(gl.VERTEX_SHADER);
      gl.shaderSource(vs, vsSrc);
      gl.compileShader(vs);
      const fs = gl.createShader(gl.FRAGMENT_SHADER);
      gl.shaderSource(fs, fsSrc);
      gl.compileShader(fs);
      prog = gl.createProgram();
      gl.attachShader(prog, vs);
      gl.attachShader(prog, fs);
      gl.linkProgram(prog);
      gl.deleteShader(vs);
      gl.deleteShader(fs);

      vbo = gl.createBuffer();
      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);

      tex = gl.createTexture();
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);

      // Offscreen 2D canvas (2nd canvas call — never touches mainCanvas 2D context).
      // Strictly preserve mainCanvas aspect ratio so title/progress bar never stretch.
      if (sdk && typeof sdk.createCanvas === "function") {
        offscreen = sdk.createCanvas();
        if (offscreen && offscreen !== mainCanvas && typeof offscreen.getContext === "function") {
          const mw = Math.max(1, mainCanvas.width || 844);
          const mh = Math.max(1, mainCanvas.height || 390);
          const scale = Math.min(1, 1280 / mw, 720 / mh);
          offscreen.width = Math.max(1, Math.round(mw * scale));
          offscreen.height = Math.max(1, Math.round(mh * scale));
          ctx2d = offscreen.getContext("2d");
        }
      }
      return true;
    } catch (_) {
      dispose();
      return false;
    }
  }

  function render(pct, statusText, force) {
    if (disposed) return;
    const now = _now();
    if (!force && (now - lastDrawMs) < 32) return;
    lastDrawMs = now;
    const p = Math.max(0, Math.min(1, Number(pct) || 0));

    if (!ensureGl()) return;
    try {
      const w = mainCanvas.width || 844;
      const h = mainCanvas.height || 390;
      gl.viewport(0, 0, w, h);

      if (ctx2d && offscreen) {
        const ow = offscreen.width;
        const oh = offscreen.height;
        const sa = g.__esSafeArea || { safeLeft: 0, safeRight: 0, safeTop: 0, safeBottom: 0, windowWidth: ow };
        const scale = sa.windowWidth > 0 ? (ow / sa.windowWidth) : 1;
        const padL = (sa.safeLeft || 0) * scale;
        const padR = (sa.safeRight || 0) * scale;
        const cx = padL + (ow - padL - padR) * 0.5;
        const cy = oh * 0.48;

        // Pure deep-space dark backdrop
        ctx2d.fillStyle = "#04060a";
        ctx2d.fillRect(0, 0, ow, oh);

        // Subtle starfield dust
        for (let i = 0; i < stars.length; i++) {
          const s = stars[i];
          ctx2d.fillStyle = "rgba(186,206,226," + s.a.toFixed(2) + ")";
          ctx2d.fillRect(s.x * ow, s.y * oh, s.r, s.r);
        }

        // Title 《沧茫星穹》
        const titleSize = Math.round(Math.max(20, Math.min(40, oh * 0.095)));
        ctx2d.textAlign = "center";
        ctx2d.textBaseline = "middle";
        ctx2d.fillStyle = "#d9e2ec";
        ctx2d.font = "600 " + titleSize + "px -apple-system, 'PingFang SC', 'Noto Sans CJK SC', sans-serif";
        ctx2d.fillText("沧 茫 星 穹", cx, cy - titleSize * 0.9);

        // Hairline metallic progress bar
        const usableW = Math.max(180, ow - padL - padR - 80);
        const barW = Math.min(360, usableW * 0.62);
        const barH = Math.max(3, Math.round(oh * 0.008));
        const bx = cx - barW * 0.5;
        const by = cy + titleSize * 0.25;

        ctx2d.fillStyle = "#12171f";
        ctx2d.fillRect(bx - 1, by - 1, barW + 2, barH + 2);
        ctx2d.strokeStyle = "rgba(128,142,160,0.45)";
        ctx2d.lineWidth = 1;
        ctx2d.strokeRect(bx - 1.5, by - 1.5, barW + 3, barH + 3);
        ctx2d.fillStyle = "#8bb4d4";
        ctx2d.fillRect(bx, by, barW * p, barH);

        // Status text
        const subSize = Math.round(Math.max(11, Math.min(18, oh * 0.036)));
        ctx2d.font = "400 " + subSize + "px -apple-system, 'PingFang SC', 'Noto Sans CJK SC', sans-serif";
        ctx2d.fillStyle = "#7e8a9a";
        ctx2d.fillText(statusText || "正在初始化引擎...", cx, by + barH + subSize * 1.65);

        gl.useProgram(prog);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, tex);
        gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, offscreen);
        gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
        const loc = gl.getAttribLocation(prog, "aPos");
        gl.enableVertexAttribArray(loc);
        gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
        gl.disableVertexAttribArray(loc);
        gl.bindBuffer(gl.ARRAY_BUFFER, null);
        gl.bindTexture(gl.TEXTURE_2D, null);
        gl.useProgram(null);
      } else {
        // Fallback: pure WebGL2 scissor hairline bar (zero shaders/2D needed)
        gl.disable(gl.SCISSOR_TEST);
        gl.clearColor(0.016, 0.024, 0.039, 1.0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        const barW = Math.round(Math.min(w * 0.48, 360));
        const barH = Math.max(3, Math.round(h * 0.008));
        const bx = Math.round((w - barW) * 0.5);
        const by = Math.round(h * 0.46);
        gl.enable(gl.SCISSOR_TEST);
        gl.scissor(bx - 1, by - 1, barW + 2, barH + 2);
        gl.clearColor(0.10, 0.12, 0.15, 1.0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.scissor(bx, by, Math.max(1, Math.round(barW * p)), barH);
        gl.clearColor(0.55, 0.71, 0.83, 1.0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        gl.disable(gl.SCISSOR_TEST);
      }
    } catch (_) {}
  }

  function dispose() {
    if (disposed) return;
    disposed = true;
    const safeGl = (fn) => {
      try { fn(); } catch (_) {}
    };
    if (gl) {
      let lost = false;
      if (typeof gl.isContextLost === "function") {
        try { lost = gl.isContextLost() === true; } catch (_) {}
      }
      if (!lost) {
        if (typeof gl.activeTexture === "function" && typeof gl.TEXTURE0 === "number") safeGl(() => gl.activeTexture(gl.TEXTURE0));
        if (typeof gl.bindTexture === "function" && typeof gl.TEXTURE_2D === "number") safeGl(() => gl.bindTexture(gl.TEXTURE_2D, null));
        if (typeof gl.bindBuffer === "function" && typeof gl.ARRAY_BUFFER === "number") safeGl(() => gl.bindBuffer(gl.ARRAY_BUFFER, null));
        if (typeof gl.useProgram === "function") safeGl(() => gl.useProgram(null));
        if (typeof gl.disable === "function" && typeof gl.SCISSOR_TEST === "number") safeGl(() => gl.disable(gl.SCISSOR_TEST));
        if (typeof gl.pixelStorei === "function" && typeof gl.UNPACK_FLIP_Y_WEBGL === "number") safeGl(() => gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false));
        if (tex && typeof gl.deleteTexture === "function") safeGl(() => gl.deleteTexture(tex));
        if (vbo && typeof gl.deleteBuffer === "function") safeGl(() => gl.deleteBuffer(vbo));
        if (prog && typeof gl.deleteProgram === "function") safeGl(() => gl.deleteProgram(prog));
        if (typeof gl.clearColor === "function") safeGl(() => gl.clearColor(0, 0, 0, 1));
      }
    }
    gl = null;
    prog = null;
    vbo = null;
    tex = null;
    ctx2d = null;
    offscreen = null;
  }

  return { render, dispose };
}

function readFileBytes(localPath) {
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  if (sdk && typeof sdk.getFileSystemManager === "function") {
    const fs = sdk.getFileSystemManager();
    return fs.readFileSync(localPath);
  }
  return null;
}

async function fetchAndMountCore(mod, tracker, perf) {
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  const tDl0 = _now();
  let bytes = null;
  let coreCached = false;
  const coreKey = (typeof bridge.extractVersionedCacheKey === "function")
    ? bridge.extractVersionedCacheKey(CONFIG.coreTarUrl, "core.tar")
    : "core.tar";
  perf.coreCacheKey = coreKey;
  if (sdk && api.lru && typeof api.lru.fetch === "function") {
    const localTar = await api.lru.fetch(coreKey, CONFIG.coreTarUrl, 0, (p) => {
      if (p && p.cached) {
        coreCached = true;
        tracker.markStageDone("core", "命中本地缓存，正在装载星图数据...", tracker.getState().coreEndPct, true);
        return;
      }
      tracker.renderDownload("core", p);
    });
    if (!coreCached && typeof api.lru.prunePrefix === "function") {
      perf.corePruned = api.lru.prunePrefix("core.tar", coreKey);
    }
    perf.coreDownloadMs = Math.round(_now() - tDl0);
    perf.coreCached = coreCached;
    bytes = readFileBytes(localTar);
    if (!bytes) {
      if (typeof api.lru.remove === "function") api.lru.remove(coreKey);
      throw new Error("Failed to read cached core.tar: " + localTar);
    }
  } else {
    const resp = await fetch(CONFIG.coreTarUrl);
    if (!resp.ok) throw new Error("Failed to fetch core.tar: HTTP " + resp.status);
    bytes = await resp.arrayBuffer();
    perf.coreDownloadMs = Math.round(_now() - tDl0);
  }
  perf.coreBytes = bytes.byteLength || 0;
  const coreEnd = tracker.getState().coreEndPct;
  tracker.markStageDone("core", "正在装载星图与界面数据...", coreEnd + 0.01, true);
  const tUnpack0 = _now();
  const count = bridge.unpackTarToFs(bytes, mod.FS);
  perf.coreUnpackMs = Math.round(_now() - tUnpack0);
  tracker.markStageDone("core", "正在准备首航星图资源...", coreEnd + 0.03, true);
  return count;
}

async function fetchAndUnpackStarterPack(mod, tracker, perf) {
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  if (!sdk || !api.lru || typeof api.lru.fetch !== "function" || !CONFIG.starterTarUrl) {
    return false;
  }
  const starterKey = (typeof bridge.extractVersionedCacheKey === "function")
    ? bridge.extractVersionedCacheKey(CONFIG.starterTarUrl, "starter.tar")
    : "starter.tar";
  perf.starterCacheKey = starterKey;

  // Instant 0ms fast path on repeat launches when starter.tar?v=<sha8> was already unpacked.
  try {
    if (typeof sdk.getStorageSync === "function" && sdk.getStorageSync(STARTER_MARKER_KEY) === starterKey) {
      perf.starterCached = true;
      perf.starterDownloadMs = 0;
      perf.starterUnpackMs = 0;
      perf.starterFiles = 0;
      tracker.markStageDone("starter", "命中本地缓存，正在启动星舰引擎...", 0.85, true);
      return true;
    }
  } catch (_) {}

  const tDl0 = _now();
  let starterCached = false;
  const localTar = await api.lru.fetch(starterKey, CONFIG.starterTarUrl, 0, (p) => {
    if (p && p.cached) {
      starterCached = true;
      tracker.markStageDone("starter", "命中本地缓存，正在装载舰船资源...", 0.75, true);
      return;
    }
    tracker.renderDownload("starter", p);
  });
  if (!starterCached && typeof api.lru.prunePrefix === "function") {
    perf.starterPruned = api.lru.prunePrefix("starter.tar", starterKey);
  }
  perf.starterDownloadMs = Math.round(_now() - tDl0);
  perf.starterCached = starterCached;

  const bytes = readFileBytes(localTar);
  if (!bytes) {
    if (typeof api.lru.remove === "function") api.lru.remove(starterKey);
    throw new Error("Failed to read starter.tar: " + localTar);
  }
  perf.starterBytes = bytes.byteLength || 0;

  tracker.markStageDone("starter", "正在写入本地资源缓存...", 0.75, true);
  const tUnpack0 = _now();
  const unpacked = await api.unpackStarterTarToLru(bytes, (done, total) => {
    const frac = total > 0 ? (done / total) : 1;
    const pct = 0.75 + frac * 0.10;
    tracker.renderMono(pct, "正在装载舰船与音效资源 (" + Math.min(99, Math.round(pct * 100)) + "%)", false, 0.99);
  });
  perf.starterUnpackMs = Math.round(_now() - tUnpack0);
  perf.starterFiles = unpacked;

  if (unpacked > 0) {
    try {
      if (typeof sdk.setStorageSync === "function") sdk.setStorageSync(STARTER_MARKER_KEY, starterKey);
    } catch (_) {}
    // Remove temporary starter.tar archive after successful unpack to reclaim USER_DATA_PATH quota.
    if (typeof api.lru.deleteFile === "function") api.lru.deleteFile(localTar);
    if (typeof api.lru.remove === "function") api.lru.remove(starterKey);
    if (typeof api.lru.flush === "function") api.lru.flush(true);
    tracker.markStageDone("starter", "星图与舰船资源就绪 (" + unpacked + " 项)", 0.85, true);
    return true;
  }
  return false;
}

async function prefetchStarterAssets(mod, tracker, perf) {
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  if (!sdk || !api.lru || typeof api.lru.fetch !== "function" || !g.__esCdnLoader) {
    perf.prefetchMs = 0;
    perf.prefetchCount = 0;
    perf.prefetchCached = 0;
    perf.prefetchBytes = 0;
    return;
  }
  const t0 = _now();
  let manifest = null;

  // Versioned asset_index.json check (if ?v=<sha8> is injected, fetch & prune old cached indexes).
  if (CONFIG.assetIndexUrl && CONFIG.assetIndexUrl.indexOf("?v=") !== -1) {
    const idxKey = (typeof bridge.extractVersionedCacheKey === "function")
      ? bridge.extractVersionedCacheKey(CONFIG.assetIndexUrl, "asset_index.json")
      : "asset_index.json";
    perf.assetIndexCacheKey = idxKey;
    try {
      const idxCachedBefore = Boolean(api.lru.get && api.lru.get(idxKey));
      const localIdx = await api.lru.fetch(idxKey, CONFIG.assetIndexUrl, 0);
      if (!idxCachedBefore && typeof api.lru.prunePrefix === "function") {
        perf.assetIndexPruned = api.lru.prunePrefix("asset_index.json", idxKey);
      }
      const idxBytes = readFileBytes(localIdx);
      if (idxBytes) {
        const dec = typeof TextDecoder !== "undefined" ? new TextDecoder("utf-8") : null;
        const text = dec ? dec.decode(new Uint8Array(idxBytes)) : String.fromCharCode.apply(null, new Uint8Array(idxBytes));
        manifest = JSON.parse(text);
        if (mod && mod.FS) {
          mod.FS.writeFile("/asset_index.json", new Uint8Array(idxBytes));
        }
        g.__esCdnLoader.manifest = manifest;
      }
    } catch (_) {
      // Fall back to /asset_index.json bundled inside core.tar.
    }
  }

  if (!manifest) {
    try {
      const raw = mod.FS.readFile("/asset_index.json", { encoding: "utf8" });
      manifest = JSON.parse(raw);
      g.__esCdnLoader.manifest = manifest;
    } catch (_) {
      perf.prefetchMs = 0;
      return;
    }
  }

  const plan = (typeof g.__esCdnLoader.collectStarterPrefetchPlan === "function")
    ? g.__esCdnLoader.collectStarterPrefetchPlan(manifest, PREFETCH_MAX_BYTES)
    : { targets: [], totalBytes: 0, skipped: 0 };
  const targets = plan.targets;
  const total = targets.length;
  perf.prefetchPlannedBytes = plan.totalBytes || 0;
  perf.prefetchSkipped = plan.skipped || 0;
  if (!total) {
    perf.prefetchMs = 0;
    return;
  }

  let done = 0;
  let cachedHits = 0;
  let downloadedBytes = 0;
  let idx = 0;
  const totalMb = ((plan.totalBytes || 0) / (1024 * 1024)).toFixed(2);

  // Fast check: if 100% already in LRU, advance instantaneously with 0 network tasks.
  let missingCount = 0;
  for (let i = 0; i < total; i++) {
    if (api.lru.get && api.lru.get(targets[i].key)) cachedHits++;
    else missingCount++;
  }
  if (missingCount === 0) {
    perf.prefetchMs = Math.round(_now() - t0);
    perf.prefetchCount = total;
    perf.prefetchCached = cachedHits;
    perf.prefetchBytes = 0;
    tracker.markStageDone("starter", "命中本地缓存，正在启动星舰引擎...", 0.85, true);
    return;
  }

  cachedHits = 0;
  const worker = async () => {
    while (idx < total) {
      const cur = targets[idx++];
      try {
        if (api.lru.get && api.lru.get(cur.key)) {
          cachedHits++;
        } else {
          await api.lru.fetch(cur.key, cur.fullUrl, cur.size);
          downloadedBytes += cur.size || 0;
        }
      } catch (_) {}
      done++;
      const frac = done / total;
      const pct = 0.50 + frac * 0.35;
      const curMb = (Math.min(downloadedBytes, plan.totalBytes || downloadedBytes) / (1024 * 1024)).toFixed(1);
      tracker.renderMono(pct, "正在准备星图资源 " + curMb + " / " + totalMb + " MB (" + Math.min(99, Math.round(pct * 100)) + "%)", false, 0.99);
    }
  };

  const workers = [];
  const n = Math.min(PREFETCH_CONCURRENCY, total);
  for (let i = 0; i < n; i++) workers.push(worker());
  await Promise.all(workers);

  perf.prefetchMs = Math.round(_now() - t0);
  perf.prefetchCount = total;
  perf.prefetchCached = cachedHits;
  perf.prefetchBytes = downloadedBytes;
}

async function boot() {
  const tBootStart = _now();
  const perf = {
    wasmInitMs: 0,
    coreDownloadMs: 0,
    coreCached: false,
    coreBytes: 0,
    coreUnpackMs: 0,
    prefetchMs: 0,
    prefetchCount: 0,
    prefetchCached: 0,
    hydrateSavesMs: 0,
    callMainMs: 0,
  };
  g.__esBootPerf = perf;

  setupUpdateManager();
  if (typeof g.__esUpdateSafeArea === "function") g.__esUpdateSafeArea();
  const sysInfo = api.getSystemInfo();
  const canvas = g.__esMainCanvas || api.createCanvas(sysInfo.screenWidth, sysInfo.screenHeight);
  console.log("[ES-Minigame] boot platform=", api.platform, "viewport=", sysInfo.screenWidth, "x", sysInfo.screenHeight, "safeArea=", JSON.stringify(g.__esSafeArea || null), "wasmPath=", CONFIG.wasmPath, "wasmSha8=", CONFIG.wasmSha8 || "none");

  const overlay = createBootOverlay(canvas);
  const sdkCheck = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  const coreKeyPreview = (typeof bridge.extractVersionedCacheKey === "function")
    ? bridge.extractVersionedCacheKey(CONFIG.coreTarUrl, "core.tar")
    : "core.tar";
  const starterKeyPreview = (typeof bridge.extractVersionedCacheKey === "function")
    ? bridge.extractVersionedCacheKey(CONFIG.starterTarUrl, "starter.tar")
    : "starter.tar";
  const coreAlreadyCached = Boolean(api.lru && typeof api.lru.get === "function" && api.lru.get(coreKeyPreview));
  let starterAlreadyCached = false;
  try {
    starterAlreadyCached = Boolean(
      !CONFIG.starterTarUrl
      || (sdkCheck && typeof sdkCheck.getStorageSync === "function" && sdkCheck.getStorageSync(STARTER_MARKER_KEY) === starterKeyPreview)
    );
  } catch (_) {}

  const tracker = createBootProgressTracker(overlay, {
    needCore: !coreAlreadyCached,
    needStarter: !starterAlreadyCached,
    coreExpectedBytes: CONFIG.coreTarExpectedBytes || (13 * 1024 * 1024),
    starterExpectedBytes: CONFIG.starterTarExpectedBytes || (14 * 1024 * 1024),
  });
  g.__esBootOverlay = overlay;
  g.__esBootProgressTracker = tracker;
  g.__esBootProgress = (pct, msg) => tracker.renderMono(pct, msg, false, 1.0);
  g.__esBootComplete = () => overlay.dispose();
  tracker.renderMono(0.02, "正在初始化星舰引擎...", true, 0.99);

  const tWasm0 = _now();
  const createEndlessSkyModule = require("./endless-sky-web.js");
  const mod = await createEndlessSkyModule({
    noInitialRun: true,
    canvas,
    instantiateWasm: (imports, receiveInstance) => {
      return api.instantiateWasm(CONFIG.wasmPath, imports, receiveInstance);
    },
    print: (text) => console.log("[ES]", text),
    printErr: (text) => console.error("[ES]", text),
  });
  perf.wasmInitMs = Math.round(_now() - tWasm0);
  tracker.renderMono(0.04, (coreAlreadyCached && starterAlreadyCached) ? "命中本地缓存，正在校验资源..." : "正在准备星图资源...", true, 0.99);

  g.Module = mod;
  g.__esFlushSaves = function (syncMode) {
    return api.flushSaves(mod.FS, Boolean(syncMode));
  };

  // Stage 1: Mount remote core.tar into Emscripten MEMFS before C++ main() runs Files::Init().
  const unpackedCount = await fetchAndMountCore(mod, tracker, perf);
  console.log("[ES-Minigame] core.tar unpacked files=", unpackedCount);

  // Hydrate persistent saves from USER_DATA_PATH/saves into MEMFS /saves.
  const tSave0 = _now();
  const saveCount = api.hydrateSaves(mod.FS);
  perf.hydrateSavesMs = Math.round(_now() - tSave0);
  console.log("[ES-Minigame] saves hydrated files=", saveCount);

  // Stage 2: Load single merged starter.tar (continuous unified 0%->100% tracker).
  // Falls back to legacy per-file prefetch only if starter.tar is unavailable.
  let starterOk = false;
  try {
    starterOk = await fetchAndUnpackStarterPack(mod, tracker, perf);
  } catch (err) {
    console.warn("[ES-Minigame] starter.tar failed, falling back to prefetch:", err);
  }
  if (!starterOk) {
    await prefetchStarterAssets(mod, tracker, perf);
  } else if (g.__esCdnLoader && !g.__esCdnLoader.manifest) {
    try {
      const raw = mod.FS.readFile("/asset_index.json", { encoding: "utf8" });
      g.__esCdnLoader.manifest = JSON.parse(raw);
    } catch (_) {}
  }

  // Persist saves and pause audio/main loop when the minigame moves to background.
  const sdk = typeof wx !== "undefined" ? wx : (typeof tt !== "undefined" ? tt : null);
  function dispatchVisibilityChange() {
    try {
      if (g.document && typeof g.document.dispatchEvent === "function") {
        const evt = (typeof Event === "function") ? new Event("visibilitychange") : { type: "visibilitychange" };
        g.document.dispatchEvent(evt);
      }
    } catch (_) {}
  }
  if (sdk && typeof sdk.onHide === "function") {
    sdk.onHide(() => {
      try {
        if (g.document) { g.document.hidden = true; g.document.visibilityState = "hidden"; }
        dispatchVisibilityChange();
        if (g.__esAudioBridge && typeof g.__esAudioBridge.pauseAll === "function") g.__esAudioBridge.pauseAll();
        if (typeof mod.pauseMainLoop === "function") mod.pauseMainLoop();
        if (api.lru && typeof api.lru.flush === "function") api.lru.flush(true);
        api.flushSaves(mod.FS, true);
      } catch (_) {}
    });
  }
  if (sdk && typeof sdk.onShow === "function") {
    sdk.onShow(() => {
      try {
        if (g.document) { g.document.hidden = false; g.document.visibilityState = "visible"; }
        dispatchVisibilityChange();
        if (typeof mod.resumeMainLoop === "function") mod.resumeMainLoop();
        if (g.__esAudioBridge && typeof g.__esAudioBridge.resumeAll === "function") g.__esAudioBridge.resumeAll();
      } catch (_) {}
    });
  }

  // Stage 3: Hand off clean WebGL2 context to C++ engine (GameLoadingPanel prewarms CJK glyphs & core sprites).
  tracker.renderMono(0.85, "正在启动星舰引擎与尾焰预热...", true, 1.0);
  overlay.dispose();

  const tMain0 = _now();
  mod.callMain([]);
  perf.callMainMs = Math.round(_now() - tMain0);
  perf.totalBootMs = Math.round(_now() - tBootStart);

  console.log(
    "[ES-BootPerf] js"
    + " wasmInit=" + perf.wasmInitMs + "ms"
    + " coreDl=" + perf.coreDownloadMs + "ms(" + (perf.coreCached ? "hit" : (perf.coreBytes / 1048576).toFixed(2) + "MB") + ",key=" + (perf.coreCacheKey || "core.tar") + ",pruned=" + (perf.corePruned || 0) + ")"
    + " unpack=" + perf.coreUnpackMs + "ms"
    + (perf.starterCacheKey
      ? (" starterDl=" + (perf.starterDownloadMs || 0) + "ms(" + (perf.starterCached ? "hit" : ((perf.starterBytes || 0) / 1048576).toFixed(2) + "MB") + ",key=" + perf.starterCacheKey + ") starterUnpack=" + (perf.starterUnpackMs || 0) + "ms(" + (perf.starterFiles || 0) + "f)")
      : (" prefetch=" + perf.prefetchMs + "ms(" + perf.prefetchCached + "/" + perf.prefetchCount + "hit," + ((perf.prefetchBytes || 0) / 1048576).toFixed(2) + "MB/" + ((perf.prefetchPlannedBytes || 0) / 1048576).toFixed(2) + "MB)"))
    + " saves=" + perf.hydrateSavesMs + "ms"
    + " callMain=" + perf.callMainMs + "ms"
    + " total=" + perf.totalBootMs + "ms"
  );
  return mod;
}

if (typeof module === "object" && module.exports) {
  module.exports = { boot, api, CONFIG, computeDownloadByteProgress, createBootProgressTracker };
}

if (!g.__ES_DEFER_AUTOBOOT) {
  boot().catch((err) => {
    console.error("[ES-Minigame] fatal boot error:", err);
  });
}
