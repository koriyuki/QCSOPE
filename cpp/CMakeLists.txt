# QCSOPE C++ kernel 擴充模組（spec §8.6、§23.1：CMake + pybind11）
# QCSOPE C++ kernel extension (spec §8.6, §23.1: CMake + pybind11)
cmake_minimum_required(VERSION 3.18)
project(qcsope_cpp LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)
find_package(pybind11 CONFIG REQUIRED)

pybind11_add_module(_kernels src/kernels.cpp)
if(MSVC)
  target_compile_options(_kernels PRIVATE /O2 /utf-8)
else()
  target_compile_options(_kernels PRIVATE -O3)
endif()

install(TARGETS _kernels DESTINATION qcsope_cpp)
