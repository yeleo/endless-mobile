cmake_minimum_required(VERSION 3.16)
project("EndlessSkyWeb" LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

option(ES_MINIGAME "Build for WeChat/Douyin Minigame sandbox (no IDBFS)" OFF)
option(ES_USE_ASYNCIFY "Enable Emscripten ASYNCIFY for blocking main loop" OFF)
option(USE_CCACHE "Use ccache compiler launcher when available" OFF)
set(ES_PRELOAD_DIR "" CACHE PATH "Optional directory to preload at / for local dev/Playwright testing")

if(USE_CCACHE)
    find_program(CCACHE_PROGRAM ccache)
    if(CCACHE_PROGRAM)
        set(CMAKE_C_COMPILER_LAUNCHER "${CCACHE_PROGRAM}")
        set(CMAKE_CXX_COMPILER_LAUNCHER "${CCACHE_PROGRAM}")
        message(STATUS "ccache enabled: ${CCACHE_PROGRAM}")
    else()
        message(WARNING "USE_CCACHE=ON requested, but ccache was not found in PATH")
    endif()
endif()

add_definitions(-DES_GLES -DGAME_DISPLAY_VERSION="V1.0")
if(ES_MINIGAME)
    add_definitions(-DES_MINIGAME=1)
endif()

# Reuse desktop/mobile source tree except main.cpp and desktop-only platform files
file(GLOB_RECURSE ES_SOURCES
    "${CMAKE_CURRENT_SOURCE_DIR}/../source/*.cpp"
)
list(FILTER ES_SOURCES EXCLUDE REGEX ".*/main\\.cpp$")
list(FILTER ES_SOURCES EXCLUDE REGEX ".*/windows/.*")
list(FILTER ES_SOURCES EXCLUDE REGEX ".*/AndroidTextInput\\.cpp$")
list(FILTER ES_SOURCES EXCLUDE REGEX ".*/Music_stub\\.cpp$")

add_executable(endless-sky-web
    "${CMAKE_CURRENT_SOURCE_DIR}/../source/main.cpp"
    ${ES_SOURCES}
)

target_include_directories(endless-sky-web PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/../source")

set(EMCC_FLAGS
    "-sUSE_SDL=2"
    "-sUSE_LIBPNG=1"
    "-sUSE_LIBJPEG=1"
    "-sUSE_ZLIB=1"
    "-sUSE_FREETYPE=1"
    "-sUSE_WEBGL2=1"
    "-sMIN_WEBGL_VERSION=2"
    "-sMAX_WEBGL_VERSION=2"
    "-sALLOW_MEMORY_GROWTH=1"
    "-sINITIAL_MEMORY=67108864"
    "-sMAXIMUM_MEMORY=201326592"
    "-sMEMORY_GROWTH_LINEAR_STEP=16777216"
    "-sFORCE_FILESYSTEM=1"
    "-sEXPORTED_FUNCTIONS=['_main','_esOnRewardedAdResult','_esOnCdnAssetReady','_esOnPlatformTextInput','_esDumpUiAudit']"
    "-sEXPORTED_RUNTIME_METHODS=['ccall','cwrap','FS','callMain']"
    # Emscripten 7.0.5 marks MINIFY_WASM_IMPORTS_AND_EXPORTS as internal; linking
    # -lexports.js officially disables import/export name minification (see link.py:1607)
    # while preserving -O3, metadce, DECLARE_ASM_MODULE_EXPORTS=1, and JS minification.
    "-lexports.js"
)

if(ES_MINIGAME)
    # Minigame sandbox: omit IDBFS and shell.html to emit separate .js + .wasm
    list(APPEND EMCC_FLAGS "-sMODULARIZE=1" "-sEXPORT_NAME=createEndlessSkyModule" "-sENVIRONMENT=web,webview")
    set_target_properties(endless-sky-web PROPERTIES SUFFIX ".js")
else()
    list(APPEND EMCC_FLAGS "-lidbfs.js" "--shell-file" "${CMAKE_CURRENT_SOURCE_DIR}/shell.html")
    set_target_properties(endless-sky-web PROPERTIES SUFFIX ".html")
endif()

if(ES_PRELOAD_DIR)
    list(APPEND EMCC_FLAGS "--preload-file" "${ES_PRELOAD_DIR}@/")
endif()

if(ES_USE_ASYNCIFY)
    list(APPEND EMCC_FLAGS "-sASYNCIFY=1")
endif()

target_compile_options(endless-sky-web PRIVATE "-O3" "-sUSE_SDL=2" "-sUSE_LIBPNG=1" "-sUSE_LIBJPEG=1" "-sUSE_ZLIB=1" "-sUSE_FREETYPE=1")
target_link_options(endless-sky-web PRIVATE ${EMCC_FLAGS})
