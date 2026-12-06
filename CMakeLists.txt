cmake_minimum_required(VERSION 3.20)
project(StreamlinePlugin CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
# Static runtime: the DLL is loaded into Blender and must not depend on a VC++ redistributable.
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded")
set(CMAKE_CXX_VISIBILITY_PRESET hidden)

add_library(streamline_client SHARED
    native/src/c_api.cpp
    native/src/client.cpp
    native/src/tcp_socket.cpp)
target_include_directories(streamline_client PUBLIC native/include PRIVATE native/src)
if(WIN32)
    target_link_libraries(streamline_client PRIVATE ws2_32)
endif()
if(MSVC)
    target_compile_options(streamline_client PRIVATE /W4 /permissive-)
endif()

add_executable(streamline_probe native/tools/probe.cpp)
target_link_libraries(streamline_probe PRIVATE streamline_client)
