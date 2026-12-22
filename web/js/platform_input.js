/**
 * Cross-platform text input overlay for Web (IME-friendly HTML <input>)
 * and WeChat/Douyin Minigames (wx.showKeyboard / tt.showKeyboard).
 * Submits UTF-8 text back to C++ via Module.ccall('esOnPlatformTextInput', ...).
 */
(function (global) {
  'use strict';

  function submitToEngine(text, autoSubmit) {
    if (typeof global.Module !== 'undefined' && typeof global.Module.ccall === 'function') {
      try {
        global.Module.ccall('esOnPlatformTextInput', null, ['string', 'number'], [String(text || ''), autoSubmit ? 1 : 0]);
        return true;
      } catch (err) {
        console.error('[input] esOnPlatformTextInput error:', err);
        return false;
      }
    }
    console.warn('[input] Module.ccall unavailable; cannot submit text input');
    return false;
  }
  global.__esSubmitTextInput = submitToEngine;

  function utf8ByteLength(ch) {
    var cp = ch.codePointAt ? ch.codePointAt(0) : ch.charCodeAt(0);
    if (cp <= 0x7f) return 1;
    if (cp <= 0x7ff) return 2;
    if (cp <= 0xffff) return 3;
    return 4;
  }

  function utf8Truncate(str, maxBytes) {
    var s = String(str || '');
    if (!maxBytes || maxBytes <= 0) return s;
    if (typeof TextEncoder !== 'undefined') {
      var enc = new TextEncoder();
      if (enc.encode(s).length <= maxBytes) return s;
      var out = '';
      for (var ch of s) {
        if (enc.encode(out + ch).length > maxBytes) break;
        out += ch;
      }
      return out;
    }
    var used = 0;
    var res = '';
    for (var c of s) {
      var bl = utf8ByteLength(c);
      if (used + bl > maxBytes) break;
      used += bl;
      res += c;
    }
    return res;
  }

  var activeMinigameCleanup = null;
  var lastKeyboardCloseTs = 0;

  function openMinigameKeyboard(sdk, title, initialText, maxBytes, submitOnConfirm) {
    if (activeMinigameCleanup) {
      activeMinigameCleanup();
      activeMinigameCleanup = null;
    }
    var launch = function () {
      var done = false;
      var lastValue = String(initialText || '');
      function cleanup() {
        if (typeof sdk.offKeyboardInput === 'function') sdk.offKeyboardInput(onInput);
        if (typeof sdk.offKeyboardConfirm === 'function') sdk.offKeyboardConfirm(onConfirm);
        if (typeof sdk.offKeyboardComplete === 'function') sdk.offKeyboardComplete(onComplete);
        if (activeMinigameCleanup === cleanup) activeMinigameCleanup = null;
      }
      function onInput(res) {
        if (done) return;
        if (res && typeof res.value === 'string') {
          lastValue = res.value;
        }
      }
      function onConfirm(res) {
        if (done) return;
        done = true;
        lastKeyboardCloseTs = Date.now();
        cleanup();
        if (typeof sdk.hideKeyboard === 'function') {
          try { sdk.hideKeyboard(); } catch (_) {}
        }
        var val = (res && typeof res.value === 'string') ? res.value : lastValue;
        submitToEngine(utf8Truncate(val, maxBytes), submitOnConfirm ? 1 : 0);
      }
      function onComplete(res) {
        if (done) return;
        done = true;
        lastKeyboardCloseTs = Date.now();
        cleanup();
        var val = (res && typeof res.value === 'string') ? res.value : lastValue;
        // User dismissed keyboard by tapping outside: write text back without auto-submitting.
        submitToEngine(utf8Truncate(val, maxBytes), 0);
      }
      activeMinigameCleanup = cleanup;
      if (typeof sdk.onKeyboardInput === 'function') sdk.onKeyboardInput(onInput);
      if (typeof sdk.onKeyboardConfirm === 'function') sdk.onKeyboardConfirm(onConfirm);
      if (typeof sdk.onKeyboardComplete === 'function') sdk.onKeyboardComplete(onComplete);
      sdk.showKeyboard({
        defaultValue: initialText || '',
        maxLength: maxBytes > 0 ? maxBytes : 128,
        multiple: false,
        confirmHold: false,
        confirmType: 'done'
      });
    };

    // Delay slightly when chaining a second keyboard (e.g. Last name -> First name)
    // so WeChat finishes hiding the previous native keyboard first.
    var elapsed = Date.now() - lastKeyboardCloseTs;
    if (elapsed < 100) {
      setTimeout(launch, 100 - elapsed);
    } else {
      launch();
    }
  }

  var overlay = null;
  var titleEl = null;
  var inputEl = null;
  var okBtn = null;
  var cancelBtn = null;
  var currentMaxBytes = 0;
  var currentAutoSubmit = 1;
  var isComposing = false;

  function ensureWebOverlay() {
    if (overlay || typeof document === 'undefined') return overlay;

    overlay = document.createElement('div');
    overlay.id = 'es-text-input-overlay';
    overlay.style.cssText = [
      'position:fixed', 'top:16px', 'left:0', 'right:0', 'margin:0 auto', 'width:fit-content',
      'z-index:2147483647', 'display:none', 'align-items:center', 'gap:8px', 'pointer-events:auto',
      'padding:10px 14px', 'border-radius:8px',
      'background:rgba(10,18,32,0.96)', 'border:1px solid #4a90b8',
      'box-shadow:0 8px 28px rgba(0,0,0,0.65)', 'color:#d8ecfa',
      'font:14px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif',
      'max-width:92vw'
    ].join(';');

    titleEl = document.createElement('span');
    titleEl.id = 'es-text-input-title';
    titleEl.style.cssText = 'color:#9ecae8;white-space:nowrap;font-weight:600;';

    inputEl = document.createElement('input');
    inputEl.id = 'es-text-input-field';
    inputEl.type = 'text';
    inputEl.autocomplete = 'off';
    inputEl.style.cssText = [
      'width:240px', 'max-width:48vw', 'padding:6px 10px', 'border-radius:4px',
      'border:1px solid #2e5d7e', 'background:#070d18', 'color:#ffffff',
      'font-size:15px', 'outline:none'
    ].join(';');

    okBtn = document.createElement('button');
    okBtn.id = 'es-text-input-ok';
    okBtn.type = 'button';
    okBtn.textContent = '确定';
    okBtn.style.cssText = [
      'padding:6px 14px', 'border-radius:4px', 'border:1px solid #4a90b8',
      'background:#1a4b6e', 'color:#ffffff', 'cursor:pointer', 'font-size:14px'
    ].join(';');

    cancelBtn = document.createElement('button');
    cancelBtn.id = 'es-text-input-cancel';
    cancelBtn.type = 'button';
    cancelBtn.textContent = '取消';
    cancelBtn.style.cssText = [
      'padding:6px 12px', 'border-radius:4px', 'border:1px solid #394b59',
      'background:#131c28', 'color:#b8c7d4', 'cursor:pointer', 'font-size:14px'
    ].join(';');

    function closeOverlay() {
      overlay.style.display = 'none';
      isComposing = false;
      var canvas = document.getElementById('canvas');
      if (canvas) {
        canvas.style.pointerEvents = '';
        if (typeof canvas.focus === 'function') canvas.focus();
      }
    }

    function confirmOverlay() {
      var val = utf8Truncate(inputEl.value || '', currentMaxBytes);
      closeOverlay();
      submitToEngine(val, currentAutoSubmit);
    }

    inputEl.addEventListener('compositionstart', function () { isComposing = true; });
    inputEl.addEventListener('compositionend', function () { isComposing = false; });
    inputEl.addEventListener('keydown', function (e) {
      e.stopPropagation();
      if (e.key === 'Enter' && !isComposing) {
        e.preventDefault();
        confirmOverlay();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        closeOverlay();
      }
    });
    inputEl.addEventListener('keyup', function (e) { e.stopPropagation(); });
    okBtn.addEventListener('click', confirmOverlay);
    cancelBtn.addEventListener('click', closeOverlay);

    overlay.appendChild(titleEl);
    overlay.appendChild(inputEl);
    overlay.appendChild(okBtn);
    overlay.appendChild(cancelBtn);
    document.body.appendChild(overlay);
    return overlay;
  }

  global.__esOpenTextInput = function (title, initialText, maxBytes, submitOnConfirm, inputMode) {
    if (typeof wx !== 'undefined' && wx && typeof wx.showKeyboard === 'function') {
      openMinigameKeyboard(wx, title, initialText, maxBytes, submitOnConfirm);
      return;
    }
    if (typeof tt !== 'undefined' && tt && typeof tt.showKeyboard === 'function') {
      openMinigameKeyboard(tt, title, initialText, maxBytes, submitOnConfirm);
      return;
    }
    if (!ensureWebOverlay()) return;
    if (typeof document !== 'undefined' && document.fullscreenElement && typeof document.exitFullscreen === 'function') {
      try { document.exitFullscreen().catch(function () {}); } catch (_) {}
    }
    currentMaxBytes = maxBytes || 0;
    currentAutoSubmit = submitOnConfirm ? 1 : 0;
    var mode = (inputMode === 'numeric' || inputMode === 'decimal') ? inputMode : 'text';
    inputEl.setAttribute('inputmode', mode);
    inputEl.setAttribute('placeholder', mode === 'text' ? '' : '请输入数字');
    titleEl.textContent = title || '请输入内容';
    inputEl.value = initialText || '';
    var canvas = document.getElementById('canvas');
    if (canvas) canvas.style.pointerEvents = 'none';
    overlay.style.display = 'flex';
    setTimeout(function () {
      inputEl.focus();
      inputEl.select();
    }, 0);
  };
})(typeof globalThis !== 'undefined' ? globalThis : (typeof GameGlobal !== 'undefined' ? GameGlobal : window));
