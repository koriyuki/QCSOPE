# Kernel 規格 · Kernel Specifications

**[中]** 本檔記錄每個核心 kernel 的輸入範圍、邊界條件與數值容差（spec §8.6、§23.5 規則 7）。每個 kernel 都是純函式，只接受 float64、complex128、int64、uint64、bool 陣列，不自行產生亂數。每個 kernel 的 conformance 向量存於 `tests/conformance/<kernel>.npz`，所有已安裝的後端（numpy / cpp / mojo）都以同一組向量驗證。

**[EN]** This file records each core kernel's input ranges, edge cases and numerical tolerances (spec §8.6, §23.5 rule 7). Kernels are pure functions over float64, complex128, int64, uint64 and bool arrays and never draw their own randomness. Conformance vectors live in `tests/conformance/<kernel>.npz`; every installed backend (numpy / cpp / mojo) is checked against the same vectors.

## 登錄 · Registration

```python
from qcsope.kernels import default_registry, get_kernel
default_registry.register("permanent_glynn", "numpy", permanent_glynn)
f = get_kernel("permanent_glynn", backend="numpy")
```

**[中]** 非 numpy 後端只能登錄已有 numpy 參考實作的 kernel。
**[EN]** A non-numpy backend may only register kernels that already have a numpy reference.

## Kernel 表 · Kernel Table

| Kernel | Signature | 加入於 Added in | 容差 Tolerance | 邊界 Edge cases |
|---|---|---|---|---|
| `sellmeier_n` | `(lam_um: f64[k], B: f64[j], C: f64[j]) -> f64[k]` | CP2 | TBD | k = 0 |
| `dilate_lossy` | `(S: c128[m,m]) -> c128[2m,2m]` | CP2 | ‖U†U − I‖ < 1e-12 | m = 1, S = 0, S unitary |
| `permanent_glynn` | `(A: c128[n,n]) -> c128` | CP5 | 1e-10 vs Ryser | n = 0 (→ 1), n = 1 |
| `permanent_glynn_batch` | `(A: c128[N,n,n]) -> c128[N]` | CP6 | 1e-12 vs `permanent_glynn` | N = 0, n = 0, 1, 2 |
| `fock_amplitudes` | `(U: c128[M,M], s: i64[M], outs: i64[r,M]) -> c128[r]` | CP5 | TBD | r = 0 |
| `sv_apply_1q` / `sv_apply_2q` / `sv_measure_project` | §8.6 | CP8 | TBD | n = 1 |
| `tableau_*`, `frame_*` | §8.6 | CP11 | exact | n = 1 |
| `uf_decode` | §8.6 | CP11 | exact | empty syndrome |
| `lindblad_rhs` | §8.6 | CP4 | TBD | d = 1 |

**[中]** CP0 只建立註冊表；各 kernel 於表中標示的 checkpoint 加入，屆時補上完整容差與 conformance 向量。
**[EN]** CP0 only creates the registry; each kernel is added in the listed checkpoint, together with its full tolerance spec and conformance vectors.
