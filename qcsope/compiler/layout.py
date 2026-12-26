"""找出裝置上單一 qubit 的物理實作（P4.5 的 CP3 子集）。

Find the physical implementation of a single qubit on the device (CP3 subset of P4.5).

* dual-rail：光源 →（解多工器 route）→ 兩條軌 → 量測 MZI → 兩個探測器 / source → demux route → two
  rails → measurement MZI → two detectors.
* polarization：光源 signal → 波片（HWP、QWP）→ PBS → 兩個探測器；idler → herald 探測器 /
  source signal → wave plates → PBS → two detectors; idler → herald detector.
"""

from __future__ import annotations

from dataclasses import dataclass

from qcsope.errors import CompileError
from qcsope.hardware import RealizedDevice

__all__ = ["QubitLayout", "find_layout", "rotator_modes"]

_SOURCE_TYPES = ("qd_single_photon_source", "spdc_source")
_DETECTOR_TYPES = ("snspd", "spad")


@dataclass(frozen=True, slots=True)
class QubitLayout:
    """一個 qubit 的物理路徑 / physical path of one qubit.

    Attributes:
        encoding: "dual_rail" 或 "polarization"。
        source: 光源 id / source id.
        source_port: 光子埠（"out" 或 "signal"）/ photon port.
        source_pol: 光源偏振（"" 或 "H"/"V"）/ source polarization.
        rotator: 實作旋轉的元件（MZI 或波片序列）/ components implementing the rotation.
        detectors: (bit 0 探測器, bit 1 探測器) / (bit-0 detector, bit-1 detector).
        demux: 解多工器 id 與送到 |0⟩、|1⟩ 軌的 route / demux id and routes to the |0⟩, |1⟩ rails.
        heralds: herald 探測器 / herald detectors.
        rail_ports: |0⟩、|1⟩ 在量測模組前的輸入模式 / input modes of |0⟩, |1⟩ before the module.
    """

    encoding: str
    source: str
    source_port: str
    source_pol: str
    rotator: tuple[str, ...]
    detectors: tuple[str, str]
    demux: str | None = None
    routes: tuple[int, int] | None = None
    heralds: tuple[str, ...] = ()
    rail_ports: tuple[tuple[str, str], tuple[str, str]] = (("", ""), ("", ""))


def rotator_modes(rd: RealizedDevice, layout: QubitLayout) -> tuple[tuple[str, str], tuple[str, str]]:
    """旋轉元件輸出 |0⟩、|1⟩ 的模式 ``(埠, 偏振)``（輸入模式為 ``layout.rail_ports``）/ the output modes
    ``(port, polarization)`` of |0⟩ and |1⟩ behind the rotator (its inputs are ``layout.rail_ports``)."""
    last = layout.rotator[-1]
    if layout.encoding == "dual_rail":
        return ((f"{last}.out0", ""), (f"{last}.out1", ""))
    out = next(p.name for p in rd.device.components[last].ports if p.kind == "optical_out")
    return ((f"{last}.{out}", "H"), (f"{last}.{out}", "V"))


def _downstream_detector(rd: RealizedDevice, port: str, depth: int = 0) -> str | None:
    """沿單一路徑往下游找探測器 / follow a single path downstream to a detector."""
    if depth > 64:
        return None
    g, comps = rd.device.graph, rd.device.components
    for e in g.outgoing(port):
        cid, _, pname = e.dst.partition(".")
        comp = comps[cid]
        if comp.type in _DETECTOR_TYPES:
            return cid
        outs = [p.name for p in comp.ports if p.kind == "optical_out"]
        if len(outs) == 1:
            found = _downstream_detector(rd, f"{cid}.{outs[0]}", depth + 1)
            if found is not None:
                return found
        del pname
    return None


def _upstream(rd: RealizedDevice, port: str, depth: int = 0) -> tuple[str, str] | None:
    """沿單一路徑往上游找解多工器輸出或光源：回傳 (元件, 埠) / trace upstream to a demux output or source."""
    if depth > 64:
        return None
    comps = rd.device.components
    for e in rd.device.graph.incoming(port):
        cid, _, pname = e.src.partition(".")
        comp = comps[cid]
        if comp.type == "active_demux" or comp.type in _SOURCE_TYPES:
            return cid, pname
        ins = [p.name for p in comp.ports if p.kind == "optical_in"]
        if len(ins) == 1:
            return _upstream(rd, f"{cid}.{ins[0]}", depth + 1)
    return None


def _text(rd: RealizedDevice, cid: str, name: str, default: str) -> str:
    fv = rd.device.components[cid].layer("design").get(name)
    return fv.text if fv is not None and fv.text else default


def find_layout(rd: RealizedDevice, qubit: int = 0) -> QubitLayout:
    """找出 qubit 的實作 / find the qubit's implementation.

    Raises:
        CompileError: COMP-E010 編碼不支援、COMP-E020 找不到可行路徑。
    """
    raw = rd.device.raw
    encoding = str(((raw.get("device") or {}).get("encoding") or {}).get("primary", "dual_rail"))
    comps = rd.device.components
    if qubit != 0:
        raise CompileError(
            "COMP-E030",
            "CP3 的裝置只有一個 qubit",
            "CP3 devices hold a single qubit",
            "使用 qubit 0",
            "use qubit 0",
        )
    if encoding == "dual_rail":
        for cid in sorted(comps):
            if comps[cid].type != "mzi":
                continue
            d0 = _downstream_detector(rd, f"{cid}.out0")
            d1 = _downstream_detector(rd, f"{cid}.out1")
            if d0 is None or d1 is None or d0 == d1:
                continue
            up0, up1 = _upstream(rd, f"{cid}.in0"), _upstream(rd, f"{cid}.in1")
            if up0 is None:
                break
            src_comp = up0[0]
            demux = None
            routes = None
            if comps[src_comp].type == "active_demux":
                demux = src_comp
                r0 = int(up0[1].removeprefix("out"))
                r1 = int(up1[1].removeprefix("out")) if up1 is not None and up1[0] == demux else r0
                routes = (r0, r1)
                src = _upstream(rd, f"{demux}.in")
                if src is None:
                    break
                source, sport = src
            else:
                source, sport = up0
            return QubitLayout(
                "dual_rail",
                source,
                sport,
                "",
                (cid,),
                (d0, d1),
                demux,
                routes,
                (),
                ((f"{cid}.in0", ""), (f"{cid}.in1", "")),
            )
        raise CompileError(
            "COMP-E020",
            "找不到「MZI → 兩個探測器」的 dual-rail 量測模組",
            "no dual-rail measurement module (MZI → two detectors) found",
            "在 connections 把一個 mzi 的 out0 與 out1 各接到一個探測器，並把它的 in0 接到光源（可經 "
            "active_demux）；範例：devices/photonic/p1_single_qubit.qhdl.yaml",
            "in connections, lead out0 and out1 of an mzi to one detector each and feed its in0 from a "
            "source (through an active_demux if there is one); example: "
            "devices/photonic/p1_single_qubit.qhdl.yaml",
        )
    if encoding == "polarization":
        for cid in sorted(comps):
            if comps[cid].type != "polarizing_beam_splitter":
                continue
            d0 = _downstream_detector(rd, f"{cid}.out_t")
            d1 = _downstream_detector(rd, f"{cid}.out_r")
            if d0 is None or d1 is None:
                continue
            plates: list[str] = []
            port = f"{cid}.in"
            found: tuple[str, str] | None = None
            for _ in range(64):
                inc = rd.device.graph.incoming(port)
                if not inc:
                    break
                up, _, upport = inc[0].src.partition(".")
                if comps[up].type in _SOURCE_TYPES:
                    found = (up, upport)
                    break
                if comps[up].type in ("half_wave_plate", "quarter_wave_plate"):
                    plates.insert(0, up)
                port = f"{up}.in"
            if found is None or not plates:
                break
            source, sport = found
            heralds: tuple[str, ...] = ()
            pol = ""
            if comps[source].type == "spdc_source":
                pol = _text(rd, source, "signal_polarization", "H")
                h = _downstream_detector(rd, f"{source}.idler")
                heralds = (h,) if h is not None else ()
            pol = pol or "H"
            first = plates[0]
            return QubitLayout(
                "polarization",
                source,
                sport,
                pol,
                tuple(plates),
                (d0, d1),
                None,
                None,
                heralds,
                ((f"{first}.in", "H"), (f"{first}.in", "V")),
            )
        raise CompileError(
            "COMP-E020",
            "找不到「波片 → PBS → 兩個探測器」的偏振量測模組",
            "no polarization measurement module (wave plates → PBS → two detectors) found",
            "在 connections 把光源經 half_wave_plate／quarter_wave_plate 接到 polarizing_beam_splitter，並"
            "把它的 out_t 與 out_r 各接到一個探測器",
            "in connections, lead a source through half_wave_plate/quarter_wave_plate to a "
            "polarizing_beam_splitter, and its out_t and out_r to one detector each",
        )
    raise CompileError(
        "COMP-E010",
        f"裝置編碼 '{encoding}' 不受支援",
        f"device encoding '{encoding}' is not supported",
        "把 QHDL 的 device.encoding.primary 改為 dual_rail 或 polarization",
        "set device.encoding.primary in the QHDL to dual_rail or polarization",
    )
