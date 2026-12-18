#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BUILD_DIR="${SCRIPT_DIR}/build"

mkdir -p "${BUILD_DIR}"
emcmake cmake -S "${SCRIPT_DIR}" -B "${BUILD_DIR}" -DCMAKE_BUILD_TYPE=Release "$@"
cmake --build "${BUILD_DIR}" -j"$(nproc 2>/dev/null || echo 4)"

if command -v wasm-opt >/dev/null 2>&1 && [ -f "${BUILD_DIR}/endless-sky-web.wasm" ]; then
  echo "Optimizing WASM size with wasm-opt -Oz..."
  wasm-opt -Oz "${BUILD_DIR}/endless-sky-web.wasm" -o "${BUILD_DIR}/endless-sky-web.opt.wasm"
  mv "${BUILD_DIR}/endless-sky-web.opt.wasm" "${BUILD_DIR}/endless-sky-web.wasm"
fi
