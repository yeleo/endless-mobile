cmake_minimum_required(VERSION 3.16)
project("EndlessSkyWeb" LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

option(ES_MINIGAME "Build for WeChat/Douyin Minigame sandbox (no IDBFS)" OFF)
option(ES_USE_ASYNCIFY "Enable Emscripten ASYNCIFY for blocking main loop" ON)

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
list(FILTER ES_SOURCES EXCLUDE REGEX ".*/test/.*")

add_executable(endless-sky-web
    "${CMAKE_CURRENT_SOURCE_DIR}/../source/main.cpp"
    ${ES_SOURCES}
)

target_include_directories(endless-sky-web PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}/../source")

set(EMCC_FLAGS
    "-sUSE_SDL=2"
    "-sUSE_LIBPNG=1"
    "-sUSE_ZLIB=1"
    "-sUSE_FREETYPE=1"
    "-sUSE_WEBGL2=1"
    "-sMIN_WEBGL_VERSION=2"
    "-sMAX_WEBGL_VERSION=2"
    "-sALLOW_MEMORY_GROWTH=1"
    "-sINITIAL_MEMORY=268435456"
    "-sFORCE_FILESYSTEM=1"
    "-lidbfs.js"
)

if(ES_USE_ASYNCIFY)
    list(APPEND EMCC_FLAGS "-sASYNCIFY=1")
endif()

target_compile_options(endless-sky-web PRIVATE "-O3" "-sUSE_SDL=2" "-sUSE_LIBPNG=1" "-sUSE_ZLIB=1" "-sUSE_FREETYPE=1")
target_link_options(endless-sky-web PRIVATE ${EMCC_FLAGS})
set_target_properties(endless-sky-web PROPERTIES SUFFIX ".html")
