"""建置 C++ kernel 擴充模組 / build the C++ kernel extension (pybind11)."""

from pybind11.setup_helpers import Pybind11Extension, build_ext
from setuptools import setup

ext = Pybind11Extension(
    "qcsope_cpp._kernels",
    ["src/kernels.cpp"],
    cxx_std=17,
    extra_compile_args=["-O3"] if __import__("sys").platform != "win32" else ["/O2", "/utf-8"],
)
setup(ext_modules=[ext], cmdclass={"build_ext": build_ext})
