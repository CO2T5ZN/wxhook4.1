cmake_minimum_required(VERSION 3.20)
project(wxhook CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
# 源码统一 UTF-8（含中文注释），避免 MSVC 按代码页 936 解析
add_compile_options($<$<CXX_COMPILER_ID:MSVC>:/utf-8>)

# MinHook: 源码在 third_party/minhook（scripts/setup_tools.sh 拉取），未提供时只编译 DLL 本体
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/../third_party/minhook/CMakeLists.txt")
  set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
  add_subdirectory("${CMAKE_CURRENT_SOURCE_DIR}/../third_party/minhook" "${CMAKE_CURRENT_BINARY_DIR}/minhook")
else()
  message(WARNING "third_party/minhook not found; building without MinHook")
  add_library(minhook INTERFACE)
endif()

file(GLOB WXHOOK_SRC ${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp)
add_library(wxhook SHARED ${WXHOOK_SRC} wxhook.def)
target_include_directories(wxhook PRIVATE src "${CMAKE_CURRENT_SOURCE_DIR}/../third_party")
target_compile_definitions(wxhook PRIVATE UNICODE _UNICODE WIN32_LEAN_AND_MEAN NOMINMAX)
target_link_libraries(wxhook PRIVATE minhook)
target_link_options(wxhook PRIVATE /EXPORT:WXHOOK_Init /EXPORT:WXHOOK_Unload)
set_target_properties(wxhook PROPERTIES OUTPUT_NAME "wxhook")
