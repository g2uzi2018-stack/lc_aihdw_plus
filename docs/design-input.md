# 给 AI 和开发者的设计文件约定

入口是 [项目 Skill](../.agents/skills/lcflow/SKILL.md)。两个能直接执行的样例分别见 [仅原理图](../examples/i2c.json) 和 [双层稳压板](../examples/meter-ldo.json)。从示例复制一份到自己的项目目录，再按需求修改。使用 UTF-8 JSON，勿重复键名。工作目录为仓库根目录。

## 从功能要求开始

可以把下面一段交给项目里的 AI，再附上原始资料。

> 使用 lcflow，先读项目 Skill。为我的传感器底板设计一个 3.3 V 的 I²C 接口。参考我提供的排针脚序，保留 SCL 和 SDA 作为独立网络。根据我给出的总线速率、负载和外接板已有的上拉电阻判断上拉方案。先给我带商品编号、引脚映射和依据的原理图。没有提供的必要参数列为待确认，不自行承诺阻值或带载能力。输出独立的立创工程、截图和未决项。

若要完整板，继续提供尺寸、固定件、禁布区、层数、器件面、工艺限制、供电与负载条件。把输入资料、设计 JSON、关键引脚清单与版本化报告放在一起。记录原图页码、手册版本和所有额外加上的元件。命令不调用外部大模型，当前 AI 助手完成设计判断并驱动它们。

## 设计 JSON

|字段|约定|
|---|---|
|name|工程名称。使用文字、数字、空格、下划线、括号、点、加减号，不能是路径。|
|parts[]|每个物理器件一个对象。id 为唯一位号，lcsc 为 C 编号。ic 必须是 catalog 返回的系统库名称，package 为同次查询返回的完整封装名。value 可选，填写后按原字符串核对。|
|parts[].pins|键为实际引脚号，值为网络名，如 `{"1":"+5V","2":"GND","3":"+5V","4":"NC","5":"3V3"}`。NC 是显式悬空，客户端两端都应保留该脚且网络为空。不得用 NC 作普通网络名。|
|powers|按实际网络声明电源与地，例如 `{"3V3":"up","GND":"down"}`。这些声明供电气检查使用，图上仍需画电源符号。|
|expect|可选的立创设计约束。`decoupling: true` 检查已声明的各路正电源是否有电容接地。`valueRange` 检查指定器件的标称值。还支持 `pairs` 和 `divider`。|
|parts[].bomRef|仅用于参考 BOM 的位号映射。例如测试排针 J1 使用原题 H2 的商品，写 `"bomRef":"H2"`。这只声明商品来源，脚序和用途必须另外复核。|
|sch.place|位号映射到 [x,y,角度]。Y 向上，坐标每单位 10 mil。先写位置，再用 geometry 读引脚 sheetAt。|
|sch.wires|数组，每项包含 net 和正交 points。每个分支和器件引脚显式落在线段端点上。命名短线需避免歧义。|
|sch.flags、sch.ports|可选。电源符号通过 net、at、kind 指定。地符号朝下，正电源朝上。多页网络需匹配端口并逐页验收。|
|pcb|仅原理图写 false。完整 PCB 声明 place、tracks，按需加 vias 和 rules。已有无铜双层板用 `verify` 和 `"mode":"placed-only"`，保留全部 place、rules 及适用的 silk，不声明铜线、过孔或铺铜。默认按 routed 验收。|
|board|新建矩形 PCB 时写明 width、height。原点为 (0,0)，PCB 单位为 mil。省略 layers 时默认双层。|
|pcb.place|物理位号映射到 [x,y,角度]。旋转后通过 geometry 的 footprints[].pads[].boardAt 重新取得坐标。|
|pcb.tracks、pcb.vias|每条线填 net、layer、width 和 points。贯穿孔填 net、at、diameter 和 drill。上层为 1，下层为 2。|
|bottomPlane|可选顶层 JSON 字段，结构为 `{"net":"GND","inset":18}`，单位为 mil。只用于矩形双层板，客户端在底层创建并重建填充。各网络仍应有独立、可由本地 DRC 验证的导电路径。|
|silk|顶层位号锚点，如 `{"U1":[300,395],"J1":[50,100,90]}`。第三项可省，默认 0°，可选 0、90、180、270。构建字号 36、线宽 6。重开核对声明的位置、角度和可见性，遮挡仍需看图。|
|aliases|仅用于 `verify --diagnose` 复查原生短接标识，如 `[["SDA","PA1"]]`。每个标识一对网名，次序不限。器件脚和 PCB 必须使用预期合并网名。|

更完整的构建器语法见安装后的 `.eda/skills/easyeda-eprj3/docs/ai-layout.md` 和 `docs/build.md`。lcflow 只覆盖其中能按商品编号与引脚做双向检查的子集。未声明的器件值、尺寸约束和自定义字段不会自动变成验收标准。普通 verify 按声明检查位姿、物料和网络，并根据 DRC 查实际铜线。用 [verify --diagnose](board-review.md) 另查已声明的直线段和过孔。两者都不能证明板框轮廓等价或电气设计正确。

## 如何复核电路要求

先从手册或项目要求确定关键条件，再录入设计。稳压示例给 +5V 和 3V3 各配一个到地的电容，要求 C1、C2 的标称值均不小于 1 µF。I²C 示例将题目选用的两颗 4.7 kΩ 电阻作为回归基准。数值要求只适用于各自示例。

`plan` 和 `verify` 调用官方 `intent.js` 并保存 `intent.json`。`build`、`layout` 和 `route` 在有约束声明时复用官方 `build.json` 的 intent 结果。成功后看 `summary.json` 的 `intentChecks` 与 `warnings`。没有声明的检查不会自动推断。遇到无法解析的数值、漏列的电源或未验证的差分参数要回到手册复核。去耦检查只证明电源与地间有电容，不能证明它靠近芯片、有效容量足够或回流合理。

## 建议的修改循环

1. 复制示例。用 catalog 查每个不同 C 编号，按数据手册和原图确定脚号与网络。需要核对参考表时附加 `--bom 物料清单.xlsx`，仅抽取子模块才加 `--subset`。
2. 只写器件和初始摆位也可先运行 geometry。修改角度、器件或封装后，重新读取坐标，不要复用上一版端点。
3. 仅原理图可在画完导线后用 `plan` 预检。做 PCB 时，已有工程按[局部布局](board-review.md#局部布局)调整副本。新工程需要自动布局时运行 `layout 设计.json --fixed J1 J2`，核对 place.json 后将采纳的摆位写回新设计。后续 build 按坐标构建，不继承锁。
4. PCB 写好显式走线后再运行 `plan` 和 `build`。试用官方布线则按给定摆位运行 [route](board-review.md#用法)，另建新板。几何有误时从 plan.log 或 build.log 的第一处问题查起。失败目录内可能有部分工程，重新构建使用另一目录。省略 --out 时自动创建唯一目录。
5. 先看截图。需要放大核对丝印、处理对话框或在界面调整时，可用 Computer Use 操作工程副本。保存后用 verify 对照设计。若手动改了位姿或器件且确认采用，应把批准的改动写回设计文件，保留上一个版本的报告再复验。已有板子在编辑器内新增的布线不会自动回写到 JSON。

### 复核已有工程

`verify` 允许从设计中省去整个 `sch`、`pcb.tracks` 和 `pcb.vias`。原理图验收需要 name、parts 和 `pcb:false`。已有 PCB 还需保留 `pcb.place` 及适用的规则、板框、丝印和铺铜要求。默认按已布线板检查飞线和完整 DRC。无铜板须显式声明 `pcb.mode` 为 `placed-only`，只验收摆位。不要用精简的复核文件重建工程。

## 诊断入口

直接调用 `lceda-pro` 需要它在 PATH 中。若只有 LCFlow 能找到客户端，运行 `.\eda.cmd doctor` 查看 `environment.client`，把下面的 `lceda-pro` 换成 `& "C:\Program Files\lceda-pro\lceda-pro.exe"`（使用实际路径）。

```powershell
.\eda.cmd --help
.\eda.cmd build --help
lceda-pro doctor | Out-String
lceda-pro session list | Out-String
lceda-pro doc api --class-name PCB_Drc --method-name check | Out-String
lceda-pro doc api --class-name PCB_Document --method-name getRatlines | Out-String
```

客户端桥接的 ok 只说明接口执行。严格 DRC 的 true、详细错误数组、实际网络表、飞线计数和本地规则结果均需核对。若命令超时，编辑器里的任务可能仍在执行，只处理能确认属于本次操作的会话。保留回执和现场，切勿结束用户其他窗口。

### 客户端通过而本地 DRC 报错

先看 `summary.json` 的 spacing，确认客户端预设名称和本地铜间距下限（mil）。默认值 10 mil 来自本项目锁定的 EPRJ3 版本，可用 `pcb.rules.clearance` 声明项目要求。客户端原始规则在 `client.json` 的 `pcb.spacing`，其中 nets 指向各网络或网络类的规则名称，rules 记录按对象、层和单位区分的间距矩阵。核对单位与当前启用规则，再按 `drc.json` 中的网络和坐标去立创实测。该流程只读取客户端规则，不会自动改写规则或放宽门槛。

## 版本与扩展

- 依赖按提交号保存在 eda-lock.json。更新前用另一份检出测试。保留 .eda 下已改动的依赖，避免覆盖定制内容。
- 按需运行 `.\eda.cmd setup --extras` 获取 CLI、API 参考 Skill 与 .eda/pro-api-sdk。要写扩展时复制到独立项目，在副本中执行 `npm.cmd ci --ignore-scripts` 与 `npm.cmd run build`。模板的 .eext 不必安装。日常操作通过客户端命令和项目脚本完成。
- 维护 lcflow/client.js 后按 [README 维护](../README.md#维护)执行类型检查、离线与实机测试。具体接口以安装版本的 doc 输出为准。
