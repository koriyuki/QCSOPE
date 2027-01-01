"""由 S 參數檔描述的光子元件（spec §23.6 PR-7）/ photonic components described by an S-parameter file.

QHDL 的 ``s_parameters`` 讓波導、定向耦合器、MZI 與 ``photonic_subcircuit`` 直接使用模擬軟體或網路分析儀匯出的矩陣。
解析模型（:mod:`qcsope.physics.em.waveguide`、:mod:`~qcsope.physics.em.coupler`、:mod:`~.mzi`）不變；
:func:`file_model` 只在元件有檔案、而且精度層級不是 L0 時選用這裡的類別。
With ``s_parameters`` in the QHDL, a waveguide, a directional coupler, an MZI or a ``photonic_subcircuit`` uses the
matrix exported by a simulator or a network analyser. The analytic models are unchanged; :func:`file_model` picks
the classes of this module only for a component that has a file and is not at L0.

* L0 是理想元件（spec §4.4），所以不讀檔案；``photonic_subcircuit`` 沒有解析模型，L0 用最接近檔案的無損矩陣 / L0 is
  the ideal part (spec §4.4) and does not use the file; a ``photonic_subcircuit`` has no analytic model, so its
  L0 is the lossless matrix nearest to the file.
* L1、L2、L3 都是檔案的矩陣：檔案取代幾何、材料與製程抽樣 / L1, L2 and L3 are all the matrix of the file, which
  replaces geometry, materials and fabrication samples.
* 優先序 / precedence: calibration ≻ 檔案 file ≻ instance、fabrication、design。

檔案不隨溫度改變。MZI 的檔案是加熱器都關閉、溫度為 293.15 K（模型的參考溫度）時的矩陣 T₀；加熱器、晶片溫度與校正
在它上面作用::

A file does not change with temperature. An MZI file is the matrix T₀ with both heaters off at 293.15 K, the
reference temperature of the models. Heaters, chip temperature and calibrations act on top of it::

    M = T₀ C(−θ_a) = P(φ_e) C(θ_b) · arm · P(φ_i)
    S = P(φ_e′ − φ_e) M P(−φ_i) C(θ_b′ − θ_b) P(φ_i′) C(θ_a′)

θ_a 不能由 T₀ 單獨決定（四個相角對應無限多組 θ_a），所以取自 QHDL 的 ``coupler_a``（或它的檔案）；θ_b、φ_i、φ_e 由 M
求得。所有設定與出廠相同時 S = T₀，與 θ_a 無關。
θ_a cannot be determined from T₀ alone, so it comes from ``coupler_a`` of the QHDL (or its file); θ_b, φ_i and φ_e
follow from M. With everything at rest S = T₀, whatever θ_a is.
"""

from __future__ import annotations

import cmath
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import ClassVar

import numpy as np
from numpy.typing import NDArray

from qcsope.errors import PhysicsError
from qcsope.hardware.device import ResolvedParam
from qcsope.hardware.diagnostics import Diagnostic
from qcsope.hardware.model import ComponentDecl, TemplateDecl
from qcsope.hardware.registry import ValidityDomain
from qcsope.hardware.s_parameters import (
    LOSS_SCALE,
    OpticalPorts,
    SParameterTable,
    bound_tables,
    optical_ports,
)
from qcsope.physics.base import C_LIGHT, Geometry, ModeTransfer, ParamMap, PhysicalComponent, overrides_model
from qcsope.physics.components.mzi import MZI
from qcsope.physics.em.coupler import DirectionalCoupler, coupler_matrix
from qcsope.physics.em.s_parameters import FileTransfer, file_transfer, shifted
from qcsope.physics.em.waveguide import Waveguide
from qcsope.physics.environment import NOMINAL_ENVIRONMENT, EnvironmentSample

__all__ = [
    "FileCoupler",
    "FileMZI",
    "FileModel",
    "FileWaveguide",
    "PartFiles",
    "PhotonicSubcircuit",
    "file_model",
]

_FILE_LEVELS = ("L1", "L2", "L3")
_FILE_DOMAIN = ValidityDomain(
    ranges={
        "wavelength": (400e-9, 2.0e-6)
    },  # 檔案自己的頻帶在求值時檢查 / the band of the file is checked on use
    assumptions_zh=("S 矩陣取自檔案：線性、被動、非時變", "反射回輸入埠或進入未使用埠的光算損耗"),
    assumptions_en=(
        "the S-matrix comes from the file: linear, passive, time-invariant",
        "light reflected into an input or sent to an unused port counts as loss",
    ),
    neglected_effects=("fab_variation", "temperature_drift"),
    references=("Arsenovic2022",),
)
_2X2 = (("in0", "in1"), ("out0", "out1"))
_DARK = 1e-150  # 避免 log(0) / avoids log(0)


def _winning(params: ParamMap, name: str) -> float | None:
    """優先於檔案的值：校正、注入或單次執行的覆寫；沒有時為 None / the value that wins over the file: a calibration, an
    injection or a per-run override; None without one."""
    p = params.get(name)
    return p.value_si if p is not None and (overrides_model(p) or p.source_ref == "override") else None


@dataclass(frozen=True, slots=True)
class PartFiles:
    """一個元件的檔案與它們的求值 / the files of one component and how they are evaluated.

    Attributes:
        component_id: QHDL 元件 id / id of the component.
        tables: 參數前綴 → 表（"" 為元件自己，``coupler_a.`` 為 template）/ parameter prefix → table ("" is the
            component itself, ``coupler_a.`` a template).
        optical: 元件的光學埠 / the optical ports of the component.
    """

    component_id: str
    tables: Mapping[str, SParameterTable]
    optical: OpticalPorts

    def transfer(
        self,
        params: ParamMap,
        wavelength_m: float,
        head: str = "",
        ports: tuple[tuple[str, ...], tuple[str, ...]] | None = None,
        path_length_m: float = 0.0,
    ) -> FileTransfer:
        """檔案在此波長的轉換矩陣，損耗乘上 ``s_parameter_loss_scale`` / the transfer matrix of a file at this
        wavelength, its loss multiplied by ``s_parameter_loss_scale``."""
        into, out = ports or (self.optical.inputs, self.optical.outputs)
        t = file_transfer(self.tables[head], out, into, wavelength_m, self.component_id, path_length_m)
        scale = params.get(f"{head}{LOSS_SCALE}")
        return t if scale is None else t.with_loss(scale.value_si)

    def mean_delay(self, params: ParamMap, wavelength_m: float) -> float:
        """元件自己的檔案的平均群延遲（s）/ the mean group delay of the component's own file (s)."""
        return self.transfer(params, wavelength_m).mean_delay()[0]

    def warnings(self, params: ParamMap, wavelength_m: float | None) -> list[Diagnostic]:
        """元件自己的檔案在此波長能不能求值，以及群延遲（被動元件的延遲不會是負的）/ whether the component's own file
        can be evaluated at this wavelength, and its group delay, which is never negative for a passive part."""
        if "" not in self.tables or wavelength_m is None:
            return []
        cid = self.component_id
        try:
            delay = self.mean_delay(params, wavelength_m)
        except PhysicsError as exc:  # 用到這個元件時才是錯誤 / an error only where the part is used
            return [Diagnostic("QHDL-W004", exc.message_zh, exc.message_en, cid, exc.hint_zh, exc.hint_en)]
        if delay >= -1e-16:
            return []
        name = self.tables[""].file
        return [
            Diagnostic(
                "QHDL-W004",
                f"{cid}：S 參數檔 {name} 的群延遲為 {delay * 1e12:.4g} ps，被動元件不會是負的",
                f"{cid}: the group delay of the S-parameter file {name} is {delay * 1e12:.4g} ps, which a passive "
                "part cannot have",
                cid,
                "通常是 time_convention 寫反了；改成另一個慣例，或用 auto",
                "usually time_convention is the wrong one; use the other one, or auto",
            )
        ]


class FileWaveguide(PhysicalComponent):
    """由檔案描述的波導 / a waveguide described by a file.

    校正、注入或覆寫的 ``loss`` 是總衰減，取代檔案的振幅；相位與延遲仍取自檔案 / a calibrated, injected or
    overridden ``loss`` is the total attenuation and replaces the amplitude of the file; phase and delay still come
    from the file.
    """

    type_name: ClassVar[str] = Waveguide.type_name
    fidelity_levels: ClassVar[tuple[str, ...]] = _FILE_LEVELS
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = dict.fromkeys(
        _FILE_LEVELS, ("waveguide_loss", "material_absorption", "material_dispersion")
    )
    validity_domains: ClassVar[dict[str, ValidityDomain]] = dict.fromkeys(_FILE_LEVELS, _FILE_DOMAIN)
    failure_modes_: ClassVar[tuple[str, ...]] = Waveguide.failure_modes_
    files: PartFiles

    def attenuation(self, params: ParamMap, wavelength_m: float) -> float:
        """總衰減係數 α（1/m）：校正、注入或覆寫的 ``loss`` ≻ 檔案；長度為 0 時為 0 / the total attenuation α (1/m):
        a calibrated, injected or overridden ``loss`` ≻ the file; 0 for a length of 0."""
        loss, length = _winning(params, "loss"), self._get(params, "length")
        if loss is not None:
            return loss
        t = abs(self.files.transfer(params, wavelength_m, path_length_m=length).matrix[0, 0])
        return -2.0 * math.log(max(t, _DARK)) / length if length > 0.0 else 0.0

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        length = self._get(params, "length")
        t = self.files.transfer(params, wavelength_m, path_length_m=length)
        matrix = t.matrix
        loss = _winning(params, "loss")
        if loss is not None:
            amplitude = math.exp(-loss * length / 2.0)
            matrix = np.array([[cmath.rect(amplitude, cmath.phase(matrix[0, 0]))]])
        delay, gdd = t.mean_delay()
        ports = self.files.optical
        return self._transfer(matrix, ports.inputs, ports.outputs, wavelength_m, delay, gdd)

    def validity_warnings(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float | None
    ) -> list[Diagnostic]:
        """另外檢查檔案，以及延遲是否符合 ``length``：群折射率要在 1 到 6 之間 / also check the file, and that its delay
        fits ``length``: a group index between 1 and 6."""
        out = super().validity_warnings(params, env, wavelength_m) + self.files.warnings(params, wavelength_m)
        length = self._opt(params, "length") or 0.0
        if out or wavelength_m is None or length <= 0.0:
            return out
        index = self.files.mean_delay(params, wavelength_m) * C_LIGHT / length
        if not 1.0 <= index <= 6.0:
            out.append(
                Diagnostic(
                    "QHDL-W004",
                    f"{self.id}：S 參數檔的延遲除以 length 得到群折射率 {index:.4g}，波導應在 1 到 6 之間",
                    f"{self.id}: the delay of the S-parameter file divided by length gives a group index of "
                    f"{index:.4g}; a waveguide has 1 to 6",
                    self.id,
                    "確認檔案屬於這個長度的波導、參考平面在波導兩端，而且取樣夠密",
                    "check that the file belongs to a waveguide of this length, that its reference planes are at the "
                    "ends, and that it is sampled finely enough",
                )
            )
        return out


def _coupler_angle(t: NDArray[np.complex128]) -> float:
    """耦合角 θ = atan2(交叉, 直通) / the coupling angle θ = atan2(cross, bar)."""
    return math.atan2(math.hypot(abs(t[0, 1]), abs(t[1, 0])), math.hypot(abs(t[0, 0]), abs(t[1, 1])))


def _turned(t: FileTransfer, angle: float) -> FileTransfer:
    """把耦合器的耦合角改變 ``angle`` / change the coupling angle of a coupler by ``angle``.

    T = L C(θ) R，R = diag(1, e^{ib})；T′ = T R⁻¹ C(Δθ) R。檔案參考平面造成的相位 b 因此保留 / the phase b that the
    reference planes of the file add is kept.
    """
    if angle == 0.0:
        return t
    m = t.matrix
    b = cmath.phase(-1j * m[0, 1] * np.conj(m[0, 0]) + 1j * m[1, 1] * np.conj(m[1, 0]))
    frame = np.diag([1.0, cmath.exp(1j * b)])
    return shifted(t, np.eye(2, dtype=complex), frame.conj() @ coupler_matrix(angle) @ frame)


class FileCoupler(PhysicalComponent):
    """由檔案描述的定向耦合器；校正的 ``coupling_angle`` 取代檔案的分光比 / a directional coupler described by a file;
    a calibrated ``coupling_angle`` replaces the splitting ratio of the file."""

    type_name: ClassVar[str] = DirectionalCoupler.type_name
    fidelity_levels: ClassVar[tuple[str, ...]] = _FILE_LEVELS
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = dict.fromkeys(
        _FILE_LEVELS, ("coupler_imbalance", "waveguide_loss", "material_dispersion")
    )
    validity_domains: ClassVar[dict[str, ValidityDomain]] = dict.fromkeys(_FILE_LEVELS, _FILE_DOMAIN)
    failure_modes_: ClassVar[tuple[str, ...]] = DirectionalCoupler.failure_modes_
    files: PartFiles

    def theta(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> float:
        """耦合角（calibration ≻ 檔案）/ coupling angle (calibration ≻ file)."""
        angle = _winning(params, "coupling_angle")
        if angle is not None:
            return angle
        return _coupler_angle(self.files.transfer(params, wavelength_m, ports=_2X2).matrix)

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        t = self.files.transfer(params, wavelength_m, ports=_2X2, path_length_m=self._get(params, "length"))
        t = _turned(t, self.theta(params, env, wavelength_m) - _coupler_angle(t.matrix))
        delays, gdd = t.delays()
        return self._transfer(t.matrix, *_2X2, wavelength_m, delays, gdd)

    def validity_warnings(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float | None
    ) -> list[Diagnostic]:
        """另外檢查檔案 / also check the file."""
        return super().validity_warnings(params, env, wavelength_m) + self.files.warnings(
            params, wavelength_m
        )


class PhotonicSubcircuit(PhysicalComponent):
    """完全由檔案描述的被動光路，埠由 QHDL 宣告 / a passive optical circuit described by a file alone; its ports are
    declared in the QHDL."""

    type_name: ClassVar[str] = "photonic_subcircuit"
    fidelity_levels: ClassVar[tuple[str, ...]] = ("L0", "L1", "L2", "L3")
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L0": (),
        **dict.fromkeys(_FILE_LEVELS, ("coupler_imbalance", "waveguide_loss", "material_dispersion")),
    }
    validity_domains: ClassVar[dict[str, ValidityDomain]] = {
        "L0": ValidityDomain(
            assumptions_zh=("最接近檔案矩陣的無損矩陣",),
            assumptions_en=("the lossless matrix nearest to that of the file",),
        ),
        **dict.fromkeys(_FILE_LEVELS, _FILE_DOMAIN),
    }
    files: PartFiles

    def get_geometry(self) -> Geometry:
        """埠由 QHDL 宣告 / the ports are declared in the QHDL."""
        ports = self.files.optical
        return Geometry(self.id, super().get_geometry().dimensions, (*ports.inputs, *ports.outputs))

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        t = self.files.transfer(params, wavelength_m)
        if self.fidelity == "L0":
            t = t.with_loss(0.0)
        delays, gdd = t.delays()
        ports = self.files.optical
        return self._transfer(t.matrix, ports.inputs, ports.outputs, wavelength_m, delays, gdd)

    def validity_warnings(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float | None
    ) -> list[Diagnostic]:
        """另外檢查檔案 / also check the file."""
        return super().validity_warnings(params, env, wavelength_m) + self.files.warnings(
            params, wavelength_m
        )


def _phase_gate(phi: float) -> NDArray[np.complex128]:
    """P(φ) = diag(e^{iφ}, 1)."""
    return np.diag([cmath.exp(1j * phi), 1.0 + 0j])


class FileMZI(PhysicalComponent):
    """自己或耦合器由檔案描述的 MZI / an MZI that, or whose couplers, are described by a file."""

    type_name: ClassVar[str] = MZI.type_name
    fidelity_levels: ClassVar[tuple[str, ...]] = _FILE_LEVELS
    effects_by_level: ClassVar[dict[str, tuple[str, ...]]] = {
        "L1": ("coupler_imbalance", "waveguide_loss", "material_dispersion"),
        **dict.fromkeys(
            ("L2", "L3"),
            (
                "coupler_imbalance",
                "waveguide_loss",
                "material_dispersion",
                "temperature_drift",
                "thermal_crosstalk",
            ),
        ),
    }
    _MZI_DOMAIN = ValidityDomain(
        ranges={
            **_FILE_DOMAIN.ranges,
            "internal_phase.power": (0.0, 0.2),
            "external_phase.power": (0.0, 0.2),
        },
        assumptions_zh=(*_FILE_DOMAIN.assumptions_zh, "檔案為加熱器關閉、293.15 K 時的矩陣；線性熱光"),
        assumptions_en=(
            *_FILE_DOMAIN.assumptions_en,
            "the file is the matrix with the heaters off at 293.15 K; linear thermo-optic response",
        ),
        neglected_effects=("fab_variation",),
        references=("Arsenovic2022", "Arbabi2013"),
    )
    validity_domains: ClassVar[dict[str, ValidityDomain]] = dict.fromkeys(_FILE_LEVELS, _MZI_DOMAIN)
    failure_modes_: ClassVar[tuple[str, ...]] = MZI.failure_modes_
    files: PartFiles

    def __init__(
        self, component_id: str, fidelity: str = "L1", settings: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(component_id, fidelity, settings)
        #: 檔案沒有描述的部分：加熱器，以及沒有檔案的耦合器與兩臂 / what the files do not describe: the heaters, and
        #: couplers and arms without a file
        self.analytic = MZI(component_id, fidelity, settings)

    def _own_file(self, params: ParamMap, wavelength_m: float) -> FileTransfer:
        length = self._get(params, "arm_length") + sum(
            self._opt(params, f"{c}.length") or 0.0 for c in ("coupler_a", "coupler_b")
        )
        return self.files.transfer(params, wavelength_m, ports=_2X2, path_length_m=length)

    def _coupler_file(self, params: ParamMap, which: str, wavelength_m: float) -> FileTransfer:
        length = self._opt(params, f"{which}.length") or 0.0
        return self.files.transfer(params, wavelength_m, f"{which}.", _2X2, length)

    def _with_files(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> tuple[dict[str, ResolvedParam], tuple[float, float, float, float]]:
        """檔案所決定的耦合角與相位，寫成參數（校正值優先），以及加熱器關閉時的 (θ_a, θ_b, φ_i, φ_e)。
        The coupling angles and phases that the files set, as parameters (calibrated ones win), and (θ_a, θ_b,
        φ_i, φ_e) with the heaters off."""
        out = dict(params)
        rest: dict[str, float] = {}
        for c in ("coupler_a", "coupler_b"):
            if f"{c}." in self.files.tables:
                rest[f"{c}.coupling_angle"] = _coupler_angle(
                    self._coupler_file(params, c, wavelength_m).matrix
                )
        if "" in self.files.tables:
            # θ_a 取自 QHDL 的耦合器，在檔案的溫度，不含製程偏差與校正 / θ_a of the coupler in the QHDL at the
            # temperature of the file, without fabrication deviation or calibration
            if "coupler_a.coupling_angle" not in rest:
                known = {
                    k: v
                    for k, v in params.items()
                    if k not in ("coupler_gap_deviation", "temperature") and "coupling_angle" not in k
                }
                # 只需要 θ_a；θ_b 給定值以免多算一次 / only θ_a is needed; θ_b is given to save its solve
                known["coupler_b.coupling_angle"] = self._design("coupler_b.coupling_angle", 0.0)
                rest["coupler_a.coupling_angle"] = self.analytic.coupler_thetas(
                    known, NOMINAL_ENVIRONMENT, wavelength_m
                )[0]
            m = self._own_file(params, wavelength_m).matrix @ coupler_matrix(
                -rest["coupler_a.coupling_angle"]
            )
            rest["coupler_b.coupling_angle"] = _coupler_angle(m)
            rest["internal_phase.offset"] = cmath.phase(
                -1j * m[1, 0] * np.conj(m[1, 1]) + 1j * m[0, 0] * np.conj(m[0, 1])
            )
            rest["external_phase.offset"] = cmath.phase(
                -1j * m[0, 1] * np.conj(m[1, 1]) + 1j * m[0, 0] * np.conj(m[1, 0])
            )
        for name, value in rest.items():
            out.setdefault(name, self._design(name, value))
        zero = (
            "coupler_a.coupling_angle",
            "coupler_b.coupling_angle",
            "internal_phase.offset",
            "external_phase.offset",
        )
        a, b, i, e = (rest.get(name, 0.0) for name in zero)
        return out, (a, b, i, e)

    def _design(self, name: str, value: float) -> ResolvedParam:
        source = next(iter(self.files.tables.values())).file
        return ResolvedParam(f"{self.id}.{name}", value, None, "design", source)

    def coupler_thetas(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float
    ) -> tuple[float, float]:
        """兩個耦合器的 θ（calibration ≻ 檔案 ≻ 幾何）/ coupling angles (calibration ≻ file ≻ geometry)."""
        given, _ = self._with_files(params, env, wavelength_m)
        return self.analytic.coupler_thetas(given, env, wavelength_m)

    def phases(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> tuple[float, float]:
        """(φ_int, φ_ext)，含檔案在加熱器關閉時的相位 / including the phases of the file with the heaters off."""
        given, _ = self._with_files(params, env, wavelength_m)
        return self.analytic.phases(given, env, wavelength_m)

    def derive_dynamics(self, params: ParamMap, env: EnvironmentSample, wavelength_m: float) -> ModeTransfer:
        given, (a0, b0, i0, e0) = self._with_files(params, env, wavelength_m)
        a, b = self.analytic.coupler_thetas(given, env, wavelength_m)
        phi_int, phi_ext = self.analytic.phases(given, env, wavelength_m)
        if "" in self.files.tables:
            t = self._own_file(params, wavelength_m)
            right = _phase_gate(-i0) @ coupler_matrix(b - b0) @ _phase_gate(phi_int) @ coupler_matrix(a)
            matrix = _phase_gate(phi_ext - e0) @ t.matrix @ coupler_matrix(-a0) @ right
            delay, gdd = t.mean_delay()
            return self._transfer(matrix, *_2X2, wavelength_m, delay, gdd)
        arm, delay = self.analytic.arm(params, env, wavelength_m)
        couplers = []
        gdd = 0.0
        for c, theta in (("coupler_a", a), ("coupler_b", b)):
            if f"{c}." in self.files.tables:
                part = self._coupler_file(params, c, wavelength_m)
                couplers.append(_turned(part, theta - _coupler_angle(part.matrix)).matrix)
                extra = part.mean_delay()
                delay, gdd = delay + extra[0], gdd + extra[1]
            else:
                couplers.append(coupler_matrix(theta, self.analytic.coupler_amplitude(params, c)))
        matrix = _phase_gate(phi_ext) @ couplers[1] @ (arm * _phase_gate(phi_int)) @ couplers[0]
        return self._transfer(matrix, *_2X2, wavelength_m, delay, gdd)

    def validity_warnings(
        self, params: ParamMap, env: EnvironmentSample, wavelength_m: float | None
    ) -> list[Diagnostic]:
        """另外檢查檔案 / also check the file."""
        return super().validity_warnings(params, env, wavelength_m) + self.files.warnings(
            params, wavelength_m
        )


#: 由檔案描述的元件 / the parts described by a file
FileModel = FileWaveguide | FileCoupler | FileMZI | PhotonicSubcircuit
_FILE_MODELS: Mapping[str, type[FileModel]] = {
    "waveguide": FileWaveguide,
    "directional_coupler": FileCoupler,
    "mzi": FileMZI,
    "photonic_subcircuit": PhotonicSubcircuit,
}


def file_model(
    comp: ComponentDecl, templates: Mapping[str, TemplateDecl], settings: Mapping[str, str]
) -> FileModel | None:
    """元件（或 MZI 的耦合器 template）有 S 參數檔時的模型；沒有檔案，或 L0 的理想元件時為 None。
    The model of a component that has an S-parameter file (or, for an MZI, whose coupler templates have one);
    None without a file and for the ideal parts of L0."""
    cls = _FILE_MODELS.get(comp.type)
    if cls is None or (comp.fidelity == "L0" and cls is not PhotonicSubcircuit):
        return None
    tables = bound_tables(comp, templates)
    if not tables:
        return None
    model = cls(comp.id, comp.fidelity, settings)
    model.files = PartFiles(comp.id, tables, optical_ports(comp.ports))
    return model
