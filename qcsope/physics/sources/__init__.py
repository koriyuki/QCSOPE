"""光源模型：量子點、SPDC（spec §7.10、§7.11）/ source models: quantum dot, SPDC.

CP3 提供 L0 與 L1（效率鏈、多光子、熱統計）；L2 主方程式、聲子、頻譜擴散與 Schmidt 分解於 CP4 加入。
CP3 provides L0 and L1 (efficiency chain, multi-photon, thermal statistics); L2 master equation,
phonons, spectral diffusion and Schmidt decomposition arrive in CP4.
"""

from qcsope.physics.sources.qd import QuantumDotSource
from qcsope.physics.sources.spdc import SPDCSource

__all__ = ["QuantumDotSource", "SPDCSource"]
