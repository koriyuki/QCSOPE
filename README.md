# QCSOPE

**以物理為基礎的量子電腦模擬器 · Physics-Based Quantum Computer Simulator (PBQCS)**

**[中]** QCSOPE 是一台在傳統電腦上執行的「虛擬量子電腦」。量子電路先被編譯成真實可製造的硬體操作（加熱器功率、電光開關、波片角度、觸發時序），再由自寫的物理引擎算出光子偵測事件。第一版以光量子（dual-rail、fusion-based）為核心，目標是在真實雜訊下展示 Grover 與 Shor 分解 15，並以 d=3 表面碼展示錯誤更正。

**[EN]** QCSOPE is a "virtual quantum computer" that runs on a classical PC. Quantum circuits are first compiled into manufacturable hardware operations (heater powers, electro-optic switches, waveplate angles, trigger timing); a home-grown physics engine then computes the photon detection events. The first version is photonic (dual-rail, fusion-based), aiming to demonstrate Grover and Shor-15 under realistic noise and error correction with a d=3 surface code.

## 狀態 · Status

**[中]** 規格階段。完整工程規格見 [spec.md](spec.md)，實作依其中的 checkpoint 表（§25）分階段進行。

**[EN]** Specification stage. The full engineering specification is [spec.md](spec.md); implementation proceeds by its checkpoint table (§25).

## 授權 · License

MIT — see [LICENSE](LICENSE).
