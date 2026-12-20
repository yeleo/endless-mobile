#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="${ES_BUILD_DIR:-${SCRIPT_DIR}/build}"
CMAKE_EXTRA_ARGS=()

if [ "${USE_CCACHE:-0}" = "1" ]; then
  CMAKE_EXTRA_ARGS+=("-DUSE_CCACHE=ON")
fi
if [ "${ES_MINIGAME:-0}" = "1" ]; then
  CMAKE_EXTRA_ARGS+=("-DES_MINIGAME=ON")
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
