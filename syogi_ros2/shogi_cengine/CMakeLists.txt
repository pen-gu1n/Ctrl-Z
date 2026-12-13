cmake_minimum_required(VERSION 3.8)
project(shogi_cengine CXX)

# ROS 2 (colcon) でも、ROSなしの素の cmake でもビルドできる。
#   ROSなし: cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build -j
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

# このパソコンのCPU向けに最適化する（配布用のバイナリを作るときは OFF にする）
option(SHOGI_NATIVE "Optimize for the build machine's CPU (-march=native)" ON)

find_package(Threads REQUIRED)
add_executable(shogi_cengine src/main.cpp src/position.cpp src/nnue.cpp src/search.cpp)
target_compile_options(shogi_cengine PRIVATE -Wall -Wextra -O3)
if(SHOGI_NATIVE)
  include(CheckCXXCompilerFlag)
  check_cxx_compiler_flag(-march=native HAS_MARCH_NATIVE)
  if(HAS_MARCH_NATIVE)
    target_compile_options(shogi_cengine PRIVATE -march=native)
  endif()
endif()
target_link_libraries(shogi_cengine Threads::Threads)

find_package(ament_cmake QUIET)
if(ament_cmake_FOUND)
  # ros2 run shogi_cengine shogi_cengine で起動できる場所に入れる
  install(TARGETS shogi_cengine DESTINATION lib/${PROJECT_NAME})
  ament_package()
else()
  install(TARGETS shogi_cengine DESTINATION bin)
endif()
