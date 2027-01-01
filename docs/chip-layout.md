# 晶片版圖 · Chip layouts

**[中]** `qcsope layout export` 把裝置晶片上的部分（波導、耦合器、MZI、相移器、電光元件與黑盒子）擺放、接線並寫成 GDS，再讀回來
檢查。版圖可以用兩種套件產生，內容相同：
**[EN]** `qcsope layout export` places and connects the on-chip part of a device (waveguides, couplers, MZIs, phase
shifters, electro-optic parts and black boxes), writes it as GDS, reads it back and checks it. Either of two packages can
make the layout; the contents are the same:

| `--engine` | 安裝 · install | 授權 · licence | 差別 · difference |
|---|---|---|---|
| `gdstk`（預設 · default）| `pip install "qcsope[layout]"` | BSL-1.0 | 圓弧彎 · bends are arcs |
| `gdsfactory` | `pip install "qcsope[layout-gdsfactory]"` | gdsfactory：MIT；KLayout：**GPL-3.0** | Euler 彎（曲率漸變，損耗較低）；每個元件與走線是有埠的 cell，可在 gdsfactory 中接著設計 · Euler bends (the curvature changes gradually, which loses less light); every part and every route is a cell with ports that gdsfactory can work with |

**[中]** KLayout 的 GPL 條款適用於散布：自己使用沒有影響；要把含有它的軟體交給別人時，請先確認授權。所以它不在任何其他 extra 中。
**[EN]** The GPL of KLayout concerns distribution: your own use is not affected, but check the licence before you hand
software that contains it to others. That is why no other extra installs it.

## 1. 匯出與檢查 · Export and check

```bash
qcsope layout export --device devices/photonic/p1_single_qubit.qhdl.yaml --gds chip.gds
qcsope layout export --device devices/photonic/p1_single_qubit.qhdl.yaml --gds chip.gds --engine gdsfactory
qcsope layout check  --device devices/photonic/p1_single_qubit.qhdl.yaml --gds chip.gds    # 修改過的檔案也可以 / also after edits
```

**[中]** 檢查只看圖形，不讀任何附帶的連線表：
- **與 QHDL 一致**：每個元件都在、埠與埠的連線相同、波導長度與耦合器尺寸相符、加熱器與電極在會起作用的位置。
- **設計規則**：線寬、間隙、彎曲半徑（直角也看得到）、不同波導不重疊也不過近、交叉的夾角至少 25°。數值取自 PDK。

**[EN]** The checks look at the shapes only and never read a netlist that came with the file:
- **Agreement with the QHDL**: every part is there, the same ports are connected, the lengths of waveguides and the
  dimensions of couplers match, and heaters and electrodes are where they act.
- **Design rules**: width, gap, bend radius (square corners included), separate waveguides neither overlap nor come too
  close, and crossings at 25° or more. The values come from the PDK.

## 2. 在 gdsfactory 中接著設計 · Continue in gdsfactory

```python
import gdsfactory as gf

from qcsope.experiment.presets import device_path
from qcsope.hardware import load_device
from qcsope.integration import gdsfactory_component, gdsfactory_pdk, load_pdk

pdk = load_pdk("qcsope-demo-sin")
gdsfactory_pdk(pdk).activate()  # 圖層與截面 strip / the layers and the cross-section strip
chip = gdsfactory_component(load_device(device_path("p1_single_qubit")), pdk)

wafer = gf.Component()
placed = wafer << chip
for port in placed.ports:  # 每個端面接一段 500 µm 的波導 / 500 µm of waveguide at every facet
    if port.port_type == "optical":
        (wafer << gf.components.straight(length=500)).connect("o1", port)
wafer.write_gds("wafer.gds")
```

**[中]** `chip` 的埠：`io:<元件>.<埠>` 是端面的光埠；`<元件>.e1`、`<元件>.e2`……依序是加熱器與電極的左右兩端，供金屬走線使用。
走線的 cell 在 `info` 中有長度與兩端的名稱；寫成 GDS 再以 gdsfactory 讀回時，埠與 `info` 仍在。
**[EN]** Ports of `chip`: `io:<component>.<port>` are the optical ports at the facets; `<component>.e1`,
`<component>.e2`, … are, in order, the left and right ends of heaters and electrodes, where metal routes attach. The cells
of routes hold their length and the names of their ends in `info`. Ports and `info` survive a GDS file that gdsfactory
reads back.

## 3. 限制 · Limits

**[中]**
- 只畫光學元件與它們的接線。金屬走線、焊墊、光柵耦合器與漸變段都不會自動產生；走線的寬度取所有元件中最窄的。
- 走線的交叉就是兩條波導直接相交。QHDL 沒有描述交叉的損耗，所以模擬也不計入。
- 這些檢查不能取代晶圓廠的 DRC。內建的 `qcsope-demo-sin` 是示範製程，用它產生的檔案標明不可製作。
- 接在 GDS path 以外圖形（多邊形）上的波導無法檢查，會列為問題。

**[EN]**
- Only optical parts and their connections are drawn. Metal routes, bond pads, grating couplers and tapers are not
  generated; routes have the width of the narrowest component.
- Where routes cross, two waveguides simply intersect. The QHDL does not describe the loss of a crossing, so the
  simulation leaves it out as well.
- These checks do not replace the DRC of a foundry. The built-in `qcsope-demo-sin` is a demonstration process, and files
  made with it are marked as not for fabrication.
- Waveguides drawn as polygons instead of GDS paths cannot be checked and are reported.
