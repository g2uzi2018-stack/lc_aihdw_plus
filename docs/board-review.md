# 整板工具取舍与复查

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

只有 `placement-candidate` 允许未布线。保留客户端原始判定和飞线数，PCB 违规明细只允许 `No Connection`。本地 placement-drc.json 仅跳过 D004、D006，仍查重叠与板边。普通 `verify` 不靠走线数量推断模式。若清线后客户端无铜而离线仍报无坐标的 D003，检查关闭后的副本有无空体删除记录，保留失败报告，不能过滤错误或调整间距过检。

## 官方能力与项目边界

2026-12-15 核对 Windows 专业版 4.1.105.0339a6cd 与[锁文件](../eda-lock.json)所列四个本地版本。照[官方 CLI 指南](https://prodocs.lceda.cn/storage/texts/api/guide/cli-for-ai.md)用安装版 `doc api`、`doc format` 确认接口。截图、缩放、移动、旋转、锁定和布线已有原生接口。后续能力以发布为准。项目只补设计声明、工作副本和跨工具核对。

|场景|原有能力与证据|本次取舍|
|---|---|---|
|网表、ERC、DRC 和飞线|[EPRJ3](https://github.com/easyeda/easyeda-eprj3-skill/tree/acb1ed3a8c25cd4365cff95198885e46902b054d/scripts) 的 erc.js、drc.js 和客户端两份 JLCEDA 网表、严格 check、getRatlines|PCB 只做一次严格 check，取分组明细，用 getDrcResult 读取同次状态、违规总数和失败规则数。ERC 失败仍收集 DRC。两份网表均逐脚对照设计。|
|镜像和同网异名|[元件 API](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_primitivecomponent.html) 有 modify 的 mirror 参数和 [createShortCircuitFlag](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_primitivecomponent.createshortcircuitflag.html)。锁定的 scripts/lib/netlist.js 调用 pinTip 未处理 isMirror，同名合并不解析短接符两端异名。|只补磁盘诊断，按实际端点和显式声明检查。拒绝跨设计网合并。客户端和 PCB 原网名仍须逐字匹配。|
|同号多焊盘、槽孔|[焊盘格式](https://prodocs.lceda.cn/cn/format/primitives/footprint/pad/) 有 relativeAngle、偏移和两轴尺寸。lib/drc.js 的 pcbGeometry 取 hole.width，D010 按短边扣单一孔径。|逐焊盘查 PAD_NET。D009 取单一孔宽，补查较短槽径与 minDrill，另给正交槽孔两轴估算，保留 D010。两轴值不能证明最窄处孔环或钻铣公差。|
|布局、布线和铺铜|已有 layout、[官方作业 API](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_document.startautorouting.html)、eda.js route 和 PrimitivePour。eda.js route 通过阻塞接口对已有工程布线。|复用布局的轮询与超时取消，在新建无铜板调用作业，保存重开，输出可编辑直线及过孔。保留显式布线作为 build 输入。|
|丝印|[文本图元](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_primitivestring.create.html) 和属性图元可写。lib/drc.js 的 D011 针对 STRING。|给已有位号增加旋转和回读。位号 ATTR 遮挡和真实字形仍看截图。|
|泪滴|[界面可添加泪滴](https://prodocs.lceda.cn/cn/pcb/tools-teardrop/)，本机 doc format 有 TPcbTeardrop。doc api 搜索 teardrop 和泪滴均无匹配。|界面按工艺复核。普通 FILL 不具有原生泪滴关联语义，未把同网渐宽区包装成自动泪滴。|
|规则|[PCB_Drc](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_drc.html) 可读取和覆盖当前配置及网络绑定。|读取间距、网络绑定和物理规则用于比对。保留本地独立阈值，不覆盖客户端配置。|

舍弃旧脚本中的固定网络与坐标、特定按键映射、板框、字体路径、计数断言、库缓存替换和规则写入。网格寻路器依赖题设障碍物和人工关键路径，无法把一个样例的结果推广到任意板。

## 用法

```powershell
.\eda.cmd route examples/meter-ldo.json
.\eda.cmd verify 设计.json 工程目录 --diagnose
```

- `route` 需要原理图导线和双层板摆位。输入另存为 original.json。seed.json 使用 placed-only，不继承旧走线和过孔。官方作业完成后按设计处理底层铜和位号，再保存重开。design.json 是本次验收依据，已有的 tracks、vias 已从这份副本移除。作业完成只表示算法结束，仍需两端严格检查、零飞线和 routed DRC。只有全部通过才有 board-checked。
- 两个入口都导出 routing.json。仅 tracks 和 vias 可复制到新设计的 pcb 下，单位 mil。每段直线独立，普通通孔保留外径和孔径。不含板框、铺铜、铜区、泪滴或走线锁。仅提取顶底层直线，排除丝印、板框等图形。inner、arcs、specialVias 分别记录内层线段及弧、外层铜弧和特殊过孔的数量，任一非零就会报错。规则见 client.json 的 pcb.spacing 和 pcb.physics，注意单位。
- `verify --diagnose` 对声明的 tracks、vias 分别计数比对。反向端点等价，保留分段、重数、网名、层、线宽和孔径。坐标按 mil 保留六位小数比对。省略字段表示仅提取该项，空数组表示要求没有该项。手工改图后不应继续用过期走线声明验收。
- diagnostics.json 仅解释单页、单板、顶层封装、唯一逻辑脚号、正交姿态、显式命名 WIRE 端点。跳过没有引脚的图纸符号和无电气符号（类型 20、21）。仅在 `verify --diagnose` 下读取 aliases，原生短接符对应 `"aliases":[["SDA","PA1"]]`，仍需真实两侧接线。NC 必须显式标注。复杂跨页、借助悬空标签传名或非标准符号请回到客户端复核。此检查不代替通用连通性分析或生产 DFM。
- 即使 diagnostics.json 的 errors 为空，仍以 summary.json 的 ok、differences、error 及原始 erc.json、drc.json 为准。工程副本路径和哈希可用于定位失败样本，不能作为通过证明。

## 诊断失败后的编辑

`route` 接受 placed-only 和 routed 两种输入。使用布局结果时，先将确认的 place.json 写回原设计的 pcb.place，再运行 route。layout 的 design.json 仍是作业前的摆位。省略 board.layers 时沿用官方双层默认值。自动布线仍需声明板宽与板高。

使用 `route` 或 `verify --diagnose` 时，先看 routing.json 的 copperLayers。即使内层没有走线，实际铜层数也必须为 2。规则预设名称不能证明叠层。逐段走线和过孔的网名必须可在设计引脚中找到，不能是 NC 或空网。遇到无网铜图形会保留原始回读并在 differences 给出索引，需在工作副本中确认其用途后再复用。坐标、线宽、过孔外径和钻径统一按 mil 保留六位小数比对，独立 DRC 仍按原始输入检查。

原理图元件、引脚和电气线段需要明确向上的 Y 轴，原理图旋转限 90° 的整数倍。PCB 封装角度由客户端复核，槽孔按焊盘局部坐标估算。若引脚落在未拆分线段中间，诊断会指出坐标和网名，包括显式 NC 和短接符。应连接的端点需拆段，不应连接的导线需移开。两条线在没有引脚的地方相交不会仅因此判错。

## 2026-12-14 实机复查

- USB 电流表的原脚号版和重映射版各有 157 个逻辑脚、160 个焊盘、4 个镜像器件、8 个短接符和 4 个槽孔。客户端重开后均零飞线、严格检查通过，补充诊断无差异。锁定脚本各报 53 条 ERC 错误和 4 条 D010 警告，故两份验收均失败。无镜像的对照版仍有 25 条 ERC 错误。删除短接声明、伪造短接、修改线宽或孔径、用原理图别名替换 PCB 网名均会报错。
- 稳压板显式走线经导出、重建、旋转 J1 位号 90°、保存重开，再次核对 27 段线和 2 个过孔，通过验收。一次官方自动布线候选为零飞线，仍出现 13 条 D001 和 4 条 D003。本地脚本把 4 条空体删除记录也计入走线，32 条中有 4 条缺坐标，客户端只有 28 条有效线段。完整保留 17 条错误。作业结果可能随客户端和设置变化。
