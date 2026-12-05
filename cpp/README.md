# qcsope-cpp

**[中]** QCSOPE 的 C++ 核心 kernel（pybind11，spec §8.6）：`permanent_glynn`、`sv_apply_1q`、`sv_apply_2q`、`sv_measure_project`、`frame_cz_layer`、`frame_inject`、`uf_decode`、`lindblad_rhs`。安裝後 `qcsope.kernels` 自動登錄為 `cpp` 後端；每個 kernel 以 `tests/conformance/*.npz` 與 NumPy 參考實作比對。設 `QCSOPE_DISABLE_CPP=1` 可停用。

**[EN]** QCSOPE's C++ core kernels (pybind11, spec §8.6). Once installed, `qcsope.kernels` registers them as the `cpp` backend; each kernel is checked against `tests/conformance/*.npz` and the NumPy reference. Set `QCSOPE_DISABLE_CPP=1` to disable.

```bash
pip install ./cpp            # CMake ≥ 3.18（scikit-build-core 自動取得）+ C++17 編譯器 / CMake (fetched by scikit-build-core) + a C++17 compiler
python -c "from qcsope.kernels import get_kernel; print(get_kernel('uf_decode', backend='cpp'))"
```
