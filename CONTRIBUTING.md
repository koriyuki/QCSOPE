# 貢獻指南 · Contributing

**[中]** [spec.md](spec.md) 是唯一權威規格。程式與規格衝突時，程式即為錯誤；若規格本身有誤，先以 PR 修改 spec（需使用者審核），再改程式。

**[EN]** [spec.md](spec.md) is the single source of truth. Code that conflicts with it is a bug; if the spec is wrong, amend it by PR first (user review required), then change the code.

## 規則 · Rules

1. **[中]** 理想閘矩陣只放在 `qcsope.gatedefs`，物理層（physics、T0、T1、channels、compiler、backends、results）與架構 plug-in 不得匯入；由 `lint-imports` 強制。
   **[EN]** Ideal gate matrices live only in `qcsope.gatedefs`; physical tiers and architecture plug-ins must not import them, enforced by `lint-imports`.
2. **[中]** 核心內一律使用 SI float64；單位只在邊界透過 `qcsope.units` 處理。
   **[EN]** The core uses SI float64 only; units are handled at the boundary via `qcsope.units`.
3. **[中]** 所有亂數來自 `qcsope.rng.RandomStreams`；kernel 不自行產生亂數。
   **[EN]** All randomness comes from `qcsope.rng.RandomStreams`; kernels never draw their own.
4. **[中]** Mojo / C++ 準備（spec §23.5）：`@dataclass(frozen=True, slots=True)`、最多一層繼承、不使用 pickle / eval / exec / metaclass / 動態 getattr 派發。
   **[EN]** Mojo / C++ readiness (spec §23.5): frozen+slots dataclasses, at most one inheritance level, no pickle / eval / exec / metaclasses / dynamic getattr dispatch.
5. **[中]** 錯誤訊息中英並列，附錯誤碼與修正建議（繼承 `qcsope.errors.QCSOPEError`）。
   **[EN]** Error messages are bilingual with an error code and a fix hint (subclass `qcsope.errors.QCSOPEError`).

## 雙語 docstring 範本 · Bilingual Docstring Template (spec §23.3)

```python
def mzi_transfer(theta: float, phi: float, couplers: CouplerPair) -> np.ndarray:
    """計算 MZI 的模式轉換矩陣。
    Compute the MZI mode-transfer matrix.

    Args:
        theta: 內部相位（rad）/ internal phase (rad).
        phi: 外部相位（rad）/ external phase (rad).
        couplers: 兩個定向耦合器 / the two directional couplers.
    Returns:
        complex128[2, 2] 有損轉換矩陣 / lossy transfer matrix.
    """
```

**[中]** 行內註解可中英擇一並在同一行附另一語言；物理公式旁必須註明出處（文獻 key 或 spec 章節）。
**[EN]** Inline comments may use one language with the other on the same line; every physics formula must cite its source (bibliography key or spec section).

## 測試 · Tests (spec §24)

- **[中]** 驗收條件 AC-NN.k 對應測試函式 `test_ac_NN_k_*`，用 `pytest -k ac_NN` 執行。**[EN]** AC-NN.k maps to `test_ac_NN_k_*`; run with `pytest -k ac_NN`.
- **[中]** 隨機斷言使用固定 seed 與 5σ 容差；超過 30 秒的測試標 `@pytest.mark.slow`。**[EN]** Random assertions use fixed seeds and 5σ tolerances; tests over 30 s are marked `slow`.
- **[中]** B1 / P1 測試分別標 `platform_b1` / `platform_p1`（spec §5.3.1）。**[EN]** Mark B1 / P1 tests with `platform_b1` / `platform_p1`.

## 合併規則 · Merge Policy (spec §24.5)

**[中]** 實作 PR 在下列條件全部成立時可自行合併：(1) Windows 與 Linux CI 全部通過；(2) 該 checkpoint 的驗收測試全部存在且通過；(3) PR 描述列出更新內容、對應的 checkpoint 條目與新增測試；(4) line coverage 不低於前一版 −1 %。修改 spec 的 PR 需使用者審核。

**[EN]** An implementation PR may be self-merged when (1) CI passes on Windows and Linux; (2) all acceptance tests of the checkpoint exist and pass; (3) the PR description lists what changed, which checkpoint items it covers and which tests were added; (4) line coverage drops by no more than 1 %. PRs that modify the spec need user review.
