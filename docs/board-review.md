# PCB 局部调整与整板复查

## 局部布局

已有无铜双层板直接复用工程副本。仅在 `pcb.mode` 明确写为 `"placed-only"` 时，`verify` 按摆位验收。保留全部器件、网络、预期位置、规则及丝印，tracks、vias 省略或写空数组，不带铺铜。该声明不会清除工程中的铜。不要对已有板运行 `layout` 来做局部修改，它会新建工程并自动重排。

1. **看图选点。** 先跑下面的 A，读 pcb.png 和 client.json。选定同网的引脚与电容焊盘，分别看供电和地端。用 `pcb_PrimitiveComponent.getAllPinsByPrimitiveId(id)` 读脚号、网络、X/Y，用 `pcb_Primitive.getPrimitivesBBox([id])` 看周围空间。PCB 坐标为 mil，中心距乘 0.0254 得 mm。多点电源网的飞线总长不能说明特定电容离引脚有多远。
2. **只改目标。** 保留 A，用官方 [eda.js run](https://github.com/easyeda/easyeda-eprj3-skill/blob/acb1ed3a8c25cd4365cff95198885e46902b054d/docs/cli.md) 在工作副本执行本次的 JS 片段。通过[器件 API](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_primitivecomponent.html) 按位号取唯一未锁定器件，调用 `await eda.pcb_PrimitiveComponent.modify(id, {x, y, rotation})`。位号遮挡时用 `pcb_PrimitiveAttribute.modify` 只改位置与方向，保留原字号。检查返回值，末尾用 `return {saved: await eda.pcb_Document.save()}`。只读观察时省去写入与保存。
3. **重开核实。** 按修改意图写 B.json，勿用回读值覆盖预期。检查 saved 后重开 B。对照 place.json、client.json、规则和局部图。板框、独立安装孔和锁定需另比，不能只看位姿。Computer Use 可在副本中放大、暂隐飞线看丝印与出线路径，再恢复显示。布线仍用显式几何与重开回读。

```powershell
# 自备 A.json（调整前）、B.json（预期摆位）和按上文返回 saved 的 edit.js。
$a = .\eda.cmd verify A.json "无铜工程" | ConvertFrom-Json
if (-not $a.ok) { throw $a.error }
$work = Join-Path $a.out 'work'
Copy-Item -LiteralPath (Join-Path $a.out 'project') -Destination $work -Recurse -ErrorAction Stop
$edit = node .eda/skills/easyeda-eprj3/scripts/eda.js run --dir $work --pcb --file edit.js | ConvertFrom-Json
if ($LASTEXITCODE -or -not $edit.value.saved) { throw '请检查本次修改和保存结果' }
.\eda.cmd verify B.json $work
```

只有 `placement-candidate` 允许未布线。保留客户端原始判定和飞线数，PCB 违规明细只允许 `No Connection`。本地 placement-drc.json 仅跳过 D004、D006，仍查重叠与板边。普通 `verify` 不靠走线数量推断模式。

## 布线与诊断

```powershell
.\eda.cmd route examples/meter-ldo.json
.\eda.cmd verify 设计.json 工程目录 --diagnose
```

- **新板自动布线**　`route` 需要原理图导线、双层板尺寸和完整摆位。可用 placed-only 或 routed 输入，省略 layers 时默认双层。采用 `layout` 的摆位前，先把确认的 place.json 写回原设计的 pcb.place。layout 的 design.json 仍是作业前的摆位。
- **保存候选**　original.json 保留输入，seed.json 是无铜起点。作业完成后按设计处理底层铜和位号，保存重开。验收用的 design.json 已去掉输入中的 tracks、vias。只有网表、摆位、飞线、客户端检查和本地 routed DRC 均符合要求才能达到 `board-checked`。
- **提取走线**　两个入口都输出 routing.json。确认 copperLayers 为 2，inner、arcs、specialVias 为 0。只支持顶底层直线和普通贯穿孔，网名必须来自设计引脚。仅 tracks、vias 可复制到新设计的 pcb 下，不含板框、铜区、铺铜、泪滴或走线锁。遇到无网铜图形，按 differences 给出的索引检查原始回读。
- **比对走线**　`verify --diagnose` 分别比对声明的 tracks、vias。省略表示仅提取，空数组要求该项为零。反向端点等价，保留分段、重数、网名、层、线宽和孔径。坐标和尺寸按 mil 保留六位小数比对，独立 DRC 仍用原始输入。改图后先更新验收依据。

## 结果有分歧时

先看 summary.json 的 ok、differences、error 和 nativeFailures，再查 client.json、erc.json 与 drc.json（无铜布局查 placement-drc.json）。本地 ERC 超时或报告无法解析时，仍会独立执行 PCB DRC。检查未完成也会记入 nativeFailures，补充诊断不能抵消原生错误。

|现象|复查方法|
|---|---|
|零飞线，仍有 D001 或 D003|按[规则和单位](design-input.md#客户端通过而本地-drc-报错)对照间距矩阵与本地阈值。D001 条数不能直接解释为短路数。无坐标的 D003 可能来自空体删除记录，检查关闭后的副本并保留原始结果。|
|镜像或短接符附近有 ERC 差异|锁定脚本的引脚端点计算和异名合并有局限。用 diagnostics.json 对照镜像后的实际端点。原生短接符需声明 `"aliases":[["SDA","PA1"]]` 并实际接线，不能跨设计网合并。客户端和 PCB 网名仍须匹配。|
|引脚落在线段中间|应连接的端点需拆段，不应连接的导线需移开。检查 NC 和短接符。两条线在无引脚处交叉不会仅因此判错。|
|同号多焊盘或槽孔告警|逐焊盘查 PAD_NET。D009、D010 使用单一孔径，另查较短槽径与 minDrill 及正交槽孔两轴估算。保留原始告警，另核最小孔环与钻铣公差。|
|位号或铜区看起来异常|放大截图查位号遮挡和真实字形。客户端内另查泪滴、铺铜、板框和固定孔。|

诊断适用于单页、单板、顶层封装、唯一逻辑脚号、正交姿态和显式命名的 WIRE 端点。原理图 Y 轴向上，旋转为 90° 的整数倍。跳过无引脚的图纸符号和无电气符号（类型 20、21）。复杂跨页、悬空标签传名和非标准符号需回到客户端复核。
