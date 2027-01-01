"""元件註冊表使用的文獻表（spec §27.F，另加少數非 spec 條目）。

Bibliography used by the component registry (spec §27.F plus a few entries not in the spec).

``needs_verify=True`` 表示尚未逐字核對原文（spec §0 的 ``[verify]``）；第一次使用該文獻數值的
checkpoint 必須先核對 DOI 與數值再寫入 ``data/literature/``（spec §22）。註冊表只引用文獻作為
「物理原理與可實現性」的依據，不從這裡取數值。
``needs_verify=True`` marks entries not yet checked against the original (spec §0 ``[verify]``);
the checkpoint that first uses numbers from one MUST verify DOI and values before writing them to
``data/literature/`` (spec §22). The registry cites papers only as evidence of principle and
realizability; no numbers are taken from here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

__all__ = ["BIBLIOGRAPHY", "Reference"]


@dataclass(frozen=True, slots=True)
class Reference:
    """一筆文獻 / one bibliography entry."""

    citation: str
    in_spec: bool
    needs_verify: bool


def _r(citation: str, in_spec: bool = True, needs_verify: bool = False) -> Reference:
    return Reference(citation, in_spec, needs_verify)


BIBLIOGRAPHY: Mapping[str, Reference] = {
    # --- spec §27.F ---
    "Arbabi2013": _r("Arbabi & Goddard, Opt. Lett. 38, 3878 (2013)", needs_verify=True),
    # S 參數與 Touchstone 檔的讀取（scikit-rf，§7.18）/ S-parameters and Touchstone files (scikit-rf, §7.18)
    "Arsenovic2022": _r("Arsenovic et al., IEEE Microw. Mag. 23(1), 98 (2022)", in_spec=False),
    "Bartolucci2023": _r("Bartolucci et al., Nat. Commun. 14, 912 (2023)"),
    "Bayerbach2023": _r("Bayerbach, D'Aurelio, van Loock & Barz, Sci. Adv. 9, eadf4080 (2023)"),
    "Browne2005": _r("Browne & Rudolph, Phys. Rev. Lett. 95, 010501 (2005)"),
    "Ciddor1996": _r("Ciddor, Appl. Opt. 35, 1566 (1996)"),
    "Delfosse2021": _r("Delfosse & Nickerson, Quantum 5, 595 (2021)"),
    # BBO 的 Sellmeier 與熱光係數（材料資料，非 §27.F）/ BBO dispersion and dn/dT (material data)
    "Eimerl1987": _r(
        "Eimerl, Davis, Velsko, Graham & Zalkin, J. Appl. Phys. 62, 1968 (1987)",
        in_spec=False,
        needs_verify=True,
    ),
    "Ghosh1999": _r("Ghosh, Opt. Commun. 163, 95 (1999)", needs_verify=True),
    "Graffitti2018": _r("Graffitti et al., Optica 5, 514 (2018)", needs_verify=True),
    "Kiraz2004": _r("Kiraz, Atatüre & Imamoğlu, Phys. Rev. A 69, 032305 (2004)"),
    "Korzh2020": _r("Korzh et al., Nat. Photon. 14, 250 (2020)"),  # data/literature/korzh2020.yaml
    "Liyanage2023": _r("Liyanage, Wu, Deters & Zhong, IEEE QCE (2023)"),  # data/literature/liyanage2023.yaml
    "Luke2015": _r("Luke et al., Opt. Lett. 40, 4823 (2015)", needs_verify=True),
    "Kato2002": _r("Kato & Takaoka, Appl. Opt. 41, 5040 (2002)", needs_verify=True),
    "Malitson1965": _r("Malitson, J. Opt. Soc. Am. 55, 1205 (1965)"),
    # 2026-12-11 逐字核對 feed-forward 延遲（data/literature/prevedel2007.yaml）/ checked word for word
    "Prevedel2007": _r("Prevedel et al., Nature 445, 65 (2007)"),
    "Fowler2012": _r("Fowler, Mariantoni, Martinis & Cleland, Phys. Rev. A 86, 032324 (2012)"),
    "Reddy2020": _r("Reddy et al., Optica 7, 1649 (2020)"),  # data/literature/reddy2020.yaml
    "Somaschi2016": _r("Somaschi et al., Nat. Photon. 10, 340 (2016)"),
    "Tomm2021": _r("Tomm et al., Nat. Nanotechnol. 16, 399 (2021)"),
    "WangC2018": _r("Wang (C.) et al., Nature 562, 101 (2018)", needs_verify=True),
    "WangH2017": _r("Wang (H.) et al., Nat. Photon. 11, 361 (2017)", needs_verify=True),
    "Yong2022": _r("Yong et al., Opt. Express 30, 7225 (2022)"),  # arXiv 2111.07890: P_π 15.9–23.0 mW
    "Zelmon1997": _r("Zelmon, Small & Jundt, J. Opt. Soc. Am. B 14, 3319 (1997)", needs_verify=True),
    "Zhai2022": _r("Zhai et al., Nat. Nanotechnol. 17, 829 (2022)"),  # data/literature/zhai2022.yaml
    # --- 非 spec 條目（未核對者標為 needs_verify）/ not in the spec (needs_verify unless checked) ---
    # 2026-12-25 對照 arXiv 全文與 Crossref 書目 / checked against the arXiv full text and Crossref:
    # 0802.0136（晶片上不同耦合長度的定向耦合器）, 2212.11600（步進馬達旋轉半波片，解析度 0.45°）
    "Politi2008": _r(
        "Politi, Cryan, Rarity, Yu & O'Brien, Silica-on-silicon waveguide quantum circuits, "
        "Science 320, 646 (2008)",
        in_spec=False,
    ),
    "Raghuram2023": _r(
        "Raghuram, Mortlock, Bromley & Cornish, A motorized rotation mount for the switching of an "
        "optical beam path in under 20 ms using polarization control, Rev. Sci. Instrum. 94, 063201 (2023)",
        in_spec=False,
    ),
    "Keller2003": _r(
        "Keller, Recent developments in compact ultrafast lasers, Nature 424, 831 (2003)",
        in_spec=False,
        needs_verify=True,
    ),
    "Yariv1973": _r(
        "Yariv, Coupled-mode theory for guided-wave optics, IEEE J. Quantum Electron. 9, 919 (1973)",
        in_spec=False,
        needs_verify=True,
    ),
    "SnyderLove1983": _r(
        "Snyder & Love, Optical Waveguide Theory, Chapman & Hall (1983)", in_spec=False, needs_verify=True
    ),
    "BornWolf1999": _r(
        "Born & Wolf, Principles of Optics, 7th ed., Cambridge University Press (1999)",
        in_spec=False,
        needs_verify=True,
    ),
    "Cova1996": _r(
        "Cova et al., Avalanche photodiodes and quenching circuits for single-photon detection, "
        "Appl. Opt. 35, 1956 (1996)",
        in_spec=False,
        needs_verify=True,
    ),
    "Hadfield2009": _r(
        "Hadfield, Single-photon detectors for optical quantum information applications, "
        "Nat. Photon. 3, 696 (2009)",
        in_spec=False,
        needs_verify=True,
    ),
}
