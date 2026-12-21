#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
BUILD_DIR="${ES_BUILD_DIR:-${SCRIPT_DIR}/build}"
CMAKE_EXTRA_ARGS=()

if [ "${USE_CCACHE:-0}" = "1" ]; then
  CMAKE_EXTRA_ARGS+=("-DUSE_CCACHE=ON")
fi
if [ "${ES_MINIGAME:-0}" = "1" ]; then
  CMAKE_EXTRA_ARGS+=("-DES_MINIGAME=ON")
fi

if [ "${ALLOW_DIRTY_SOURCE:-0}" != "1" ] && command -v git >/dev/null 2>&1; then
  if [ -n "$(git -C "${REPO_ROOT}" status --porcelain -- source/)" ]; then
    echo "Warning: source/ has uncommitted local changes (proceeding since ALLOW_DIRTY_SOURCE check is advisory in dev build)."
  fi
fi

INJECT_SCRIPT="${REPO_ROOT}/scripts/inject_hardcoded.py"
if [ -f "${INJECT_SCRIPT}" ]; then
  trap 'python3 "${INJECT_SCRIPT}" --restore || true' EXIT
  python3 "${INJECT_SCRIPT}" --strict
fi

mkdir -p "${BUILD_DIR}"
emcmake cmake -S "${SCRIPT_DIR}" -B "${BUILD_DIR}" -DCMAKE_BUILD_TYPE=Release "${CMAKE_EXTRA_ARGS[@]}" "$@"
cmake --build "${BUILD_DIR}" -j"$(nproc 2>/dev/null || echo 4)"

if command -v wasm-opt >/dev/null 2>&1 && [ -f "${BUILD_DIR}/endless-sky-web.wasm" ]; then
  echo "Optimizing WASM size with wasm-opt -Oz..."
  wasm-opt -Oz \
    --enable-bulk-memory-opt \
    --enable-nontrapping-float-to-int \
    --enable-sign-ext \
    --enable-mutable-globals \
    "${BUILD_DIR}/endless-sky-web.wasm" -o "${BUILD_DIR}/endless-sky-web.opt.wasm"
  mv "${BUILD_DIR}/endless-sky-web.opt.wasm" "${BUILD_DIR}/endless-sky-web.wasm"
fi

if [ -f "${BUILD_DIR}/endless-sky-web.wasm" ]; then
  echo "Compressing WASM with gzip -9..."
  gzip -9 -k -f "${BUILD_DIR}/endless-sky-web.wasm"
  if command -v brotli >/dev/null 2>&1; then
    echo "Compressing WASM with brotli -q 11..."
    brotli -q 11 -f -k "${BUILD_DIR}/endless-sky-web.wasm"
  elif python3 -c "import brotli" >/dev/null 2>&1; then
    echo "Compressing WASM with python brotli (q=11)..."
    python3 -c "import brotli, pathlib; p=pathlib.Path('${BUILD_DIR}/endless-sky-web.wasm'); out=p.with_suffix('.wasm.br'); out.write_bytes(brotli.compress(p.read_bytes(), quality=11)); print(f'Wrote {out} ({out.stat().st_size} bytes)')"
  elif command -v node >/dev/null 2>&1; then
    echo "Compressing WASM with node zlib brotli (q=11)..."
    node -e "const fs=require('fs'),z=require('zlib'); const d=fs.readFileSync('${BUILD_DIR}/endless-sky-web.wasm'); const o=z.brotliCompressSync(d,{params:{[z.constants.BROTLI_PARAM_QUALITY]:11,[z.constants.BROTLI_PARAM_SIZE_HINT]:d.length}}); fs.writeFileSync('${BUILD_DIR}/endless-sky-web.wasm.br',o); console.log('Wrote ${BUILD_DIR}/endless-sky-web.wasm.br ('+o.length+' bytes)');"
  else
    echo "Warning: brotli not found; skipping endless-sky-web.wasm.br generation"
  fi
fi

if [ -f "${BUILD_DIR}/endless-sky-web.data" ]; then
  echo "Compressing .data with gzip -9..."
  gzip -9 -k -f "${BUILD_DIR}/endless-sky-web.data"
  if command -v brotli >/dev/null 2>&1; then
    brotli -q 11 -f -k "${BUILD_DIR}/endless-sky-web.data"
  fi
fi
