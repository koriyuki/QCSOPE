"""探測器模型（spec §7.12）/ detector models.

CP3 提供 L0/L1 門檻式 POVM（效率、暗計數、抖動）；dead time、afterpulse 與飽和於 CP4 加入。
CP3 provides L0/L1 threshold POVMs (efficiency, dark counts, jitter); dead time, afterpulsing and
saturation arrive in CP4.
"""

from qcsope.physics.detectors.snspd import SNSPD
from qcsope.physics.detectors.spad import SPAD
from qcsope.physics.detectors.threshold import threshold_response

__all__ = ["SNSPD", "SPAD", "threshold_response"]
