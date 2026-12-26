"""單 qubit 旋轉的角度代數（四元數），供 P2 分解使用（spec §10.3）。

Angle algebra for single-qubit rotations (unit quaternions), used by the P2 decomposition.

規則以角度而非矩陣表示：每個閘對應一個旋轉軸與角度，組合以四元數乘法完成，全域相位丟棄。
Rules are angles, not matrices: each gate is an axis and an angle, composition is quaternion
multiplication, and global phases are dropped. 這裡不產生任何作用在態上的矩陣，物理求解器也不使用它。
Nothing here acts on states, and the physics solvers never see it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from qcsope.errors import CompileError
from qcsope.frontend.ir import LogicalOp

__all__ = ["Rotation", "rotation_of"]

_R2 = 1.0 / math.sqrt(2.0)


@dataclass(frozen=True, slots=True)
class Rotation:
    """單位四元數 (w, x, y, z)：繞軸 n 轉 α 為 (cos α/2, sin α/2 · n) / unit quaternion."""

    w: float = 1.0
    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    @staticmethod
    def axis_angle(nx: float, ny: float, nz: float, angle: float) -> Rotation:
        """繞單位軸 (nx, ny, nz) 轉 angle / rotation by ``angle`` about a unit axis."""
        s = math.sin(angle / 2.0)
        return Rotation(math.cos(angle / 2.0), s * nx, s * ny, s * nz)

    def then(self, other: Rotation) -> Rotation:
        """先 self 後 other（other · self）/ self followed by other."""
        a, b = other, self
        return Rotation(
            a.w * b.w - a.x * b.x - a.y * b.y - a.z * b.z,
            a.w * b.x + a.x * b.w + a.y * b.z - a.z * b.y,
            a.w * b.y - a.x * b.z + a.y * b.w + a.z * b.x,
            a.w * b.z + a.x * b.y - a.y * b.x + a.z * b.w,
        ).normalized()

    def normalized(self) -> Rotation:
        """正規化 / normalize."""
        n = math.sqrt(self.w**2 + self.x**2 + self.y**2 + self.z**2)
        return Rotation(self.w / n, self.x / n, self.y / n, self.z / n)

    def inverse(self) -> Rotation:
        """反旋轉 / the inverse rotation."""
        return Rotation(self.w, -self.x, -self.y, -self.z)

    def apply(self, v: tuple[float, float, float]) -> tuple[float, float, float]:
        """旋轉 Bloch 向量 / rotate a Bloch vector."""
        w, x, y, z = self.w, self.x, self.y, self.z
        vx, vy, vz = v
        # v' = v + 2w (q × v) + 2 q × (q × v)
        cx, cy, cz = y * vz - z * vy, z * vx - x * vz, x * vy - y * vx
        ccx, ccy, ccz = y * cz - z * cy, z * cx - x * cz, x * cy - y * cx
        return (vx + 2 * (w * cx + ccx), vy + 2 * (w * cy + ccy), vz + 2 * (w * cz + ccz))

    def bloch_of_zero(self) -> tuple[float, float]:
        """W|0⟩ 的 Bloch 角 (θ, φ)（θ ∈ [0, π]）/ Bloch angles of W|0⟩."""
        vx, vy, vz = self.apply((0.0, 0.0, 1.0))
        theta = math.acos(max(-1.0, min(1.0, vz)))
        phi = math.atan2(vy, vx) if math.hypot(vx, vy) > 1e-15 else 0.0
        phi %= 2 * math.pi
        if phi > 2 * math.pi - 1e-12:
            phi = 0.0
        return theta, phi

    def euler_zyz(self) -> tuple[float, float, float]:
        """W = Rz(α) Ry(β) Rz(γ)（至全域相位）的 (α, β, γ) / ZYZ Euler angles up to global phase."""
        w, x, y, z = self.w, self.x, self.y, self.z
        # W = cos(β/2) e^{-i(α+γ)/2}… with quaternion (w, x, y, z) ↔ w − i(xX + yY + zZ)
        beta = 2.0 * math.atan2(math.hypot(x, y), math.hypot(w, z))
        sum_ = math.atan2(z, w)  # (α+γ)/2
        dif = math.atan2(-x, y) if math.hypot(x, y) > 1e-15 else 0.0  # (α−γ)/2
        return (sum_ + dif, beta, sum_ - dif)


def rotation_of(op: LogicalOp) -> Rotation:
    """單 qubit 閘的旋轉 / rotation of a single-qubit gate.

    Raises:
        CompileError: COMP-E001，未知或非單 qubit 閘 / unknown or multi-qubit gate.
    """
    pi = math.pi
    name, p = op.name, op.params
    table: dict[str, Rotation] = {
        "h": Rotation.axis_angle(_R2, 0.0, _R2, pi),
        "x": Rotation.axis_angle(1.0, 0.0, 0.0, pi),
        "y": Rotation.axis_angle(0.0, 1.0, 0.0, pi),
        "z": Rotation.axis_angle(0.0, 0.0, 1.0, pi),
        "s": Rotation.axis_angle(0.0, 0.0, 1.0, pi / 2),
        "sdg": Rotation.axis_angle(0.0, 0.0, 1.0, -pi / 2),
        "t": Rotation.axis_angle(0.0, 0.0, 1.0, pi / 4),
        "tdg": Rotation.axis_angle(0.0, 0.0, 1.0, -pi / 4),
    }
    if name in table:
        return table[name]
    if name == "rx":
        return Rotation.axis_angle(1.0, 0.0, 0.0, p[0])
    if name == "ry":
        return Rotation.axis_angle(0.0, 1.0, 0.0, p[0])
    if name == "rz":
        return Rotation.axis_angle(0.0, 0.0, 1.0, p[0])
    if name == "u":
        th, ph, la = p
        return (
            Rotation.axis_angle(0.0, 0.0, 1.0, la)
            .then(Rotation.axis_angle(0.0, 1.0, 0.0, th))
            .then(Rotation.axis_angle(0.0, 0.0, 1.0, ph))
        )
    raise CompileError(
        "COMP-E001",
        f"'{name}' 不是單 qubit 閘",
        f"'{name}' is not a single-qubit gate",
        f"可用：{', '.join([*table, 'rx', 'ry', 'rz', 'u'])}；多 qubit 閘先以 "
        "qcsope.frontend.prepare_circuit 與原生閘轉換拆解",
        f"available: {', '.join([*table, 'rx', 'ry', 'rz', 'u'])}; decompose multi-qubit gates first with "
        "qcsope.frontend.prepare_circuit and the native-gate lowering",
    )
