# 实机验收与能力边界

2026-12-13 在 Windows 上测试。客户端 4.1.105.0339a6cd，Python 3.12.13，Node 24.22.3。依赖见 [eda-lock.json](../eda-lock.json)、[uv.lock](../uv.lock) 和 [package-lock.json](../package-lock.json)。新版本、新器件库或新工况需要重新验证。

## 复测

在仓库根目录执行。默认 setup 只需要官方 EPRJ3 脚本。最后一条命令会启动专业版，通过系统库生成真实工程，单独写入 runs。每个输出目录的 summary.json 和截图对应一次运行。

```powershell
.\eda.cmd setup
uv run --frozen python -m unittest discover -s tests
npm.cmd ci --ignore-scripts
npm.cmd run typecheck
uv run --frozen python -m unittest discover -s tests -p live_examples.py -v
```

本轮通过 30 项离线测试、TypeScript 静态检查和 4 项实机集成测试。实机测试包含主动构造的错误，只有工具拒绝相应输入才算该测试通过。

|场景|观察结果|
|---|---|
|稳压测试板|U1、C1、C2 加测试排针 J1。板框 650 × 460 mil，4 件、13 个焊盘，其中 12 脚联网、1 脚 NC。27 段走线、2 个过孔、1 块底层地铜。重开后 0 飞线，两端网表、客户端 DRC 与本地 routed DRC 均通过。|
|编辑器改图后复核|在输入中省略 sch、tracks、vias，只保留预期物料、连接、摆位和规则等信息。verify 仍从保存的工程副本读得相同铜线统计。再把 U1.4 的预期网络从 NC 改成 GND，客户端两端 DRC 仍通过，LCFlow 在两份导出中各检出一处差异。原工程文件哈希不变。|
|I²C 接口|4 件、10 脚，原理图验收通过。复核 3V3 去耦和两颗 4.7 kΩ 标称值。没有生成 PCB，未按具体总线速度和电容验算时序。|
|错误设计预检|把 C2 从 3V3 移到 +5V，并把标称值改成 100 nF。plan 在生成工程前同时报出 I002 缺少去耦与 I004 低于示例的 1 µF 要求。|
|官方布局|从无铜工程调用 startAutoLayout。J1 保持锁定在 (325,100,0°)，其余器件移动。重开后 9 条飞线。仅在 placement-candidate 阶段允许跳过 D004、D006，走线、过孔、铺铜计数均为 0。|

## 立创自动布线对照实验

为评估是否启用默认自动布线，另建两份无铜测试工程，使用桌面客户端 `PCB_Document.startAutoRouting()` 的默认配置。轮询到 completed 后保存，按同一要求加入底层 GND 铺铜，独立重开、对照实际摆位和网表，并执行本地 routed DRC。未放宽默认 10 mil 间距。该实验与日常 build 分开，结果仅代表此次小板。

|摆位和布线|客户端 DRC|飞线|本地规则结果|
|---|---|---:|---|
|示例摆位和显式走线|通过|0|通过|
|固定 J1 的自动布局，再自动布线|通过|0|18 条 D001 间距记录，拒绝验收|
|保持示例全部摆位，仅自动布线|通过|0|13 条 D001，另有 4 条无有效坐标的 D003，拒绝验收|

从两份工程读取 `getCurrentRuleConfiguration` 和 `getNetRules`，三个网络均用默认间距。客户端预设为 `JLCPCB Capability(Two Layers Board)`，默认铜厚规则 `copperThickness1oz` 顶层矩阵中，线到线约 0.102 mm（4.02 mil），线到贴片或通孔焊盘约 0.152 mm（5.98 mil）。本地脚本默认按 10 mil 检查，焊盘包围框近似也会影响结果。D001 记录数不能直接解释为短路数。

第三组有 4 条空体 LINE 记录。在独立诊断副本中只移除这 4 条空记录再跑本地检查，D003 消失，13 条 D001 保留。正式验收保留原始结果。遇到这类分歧应查看 drc.json 的位置和网络，在立创中量测并核对工艺规则。

自动布局版的截图还显示 C2 位号倒置并压在相邻 C1 的焊盘区域。当前使用显式走线构建。界面或自动布线产生的改动可保存后交给 verify，再检查截图和规则差异。实验没有比较纯鼠标操作和 API 的耗时或成功率。

## 资料覆盖与未验项

七组参考 BOM 共 435 个物理位号，含 24 个未指定精确商品编号的安装孔。已核对数量与位号，并生成参考原理图预览。多单元运放 U4.1 至 U4.4 计为一个物理器件。完整整板验证仅限上述稳压测试板，未复刻七张整板。原始作业资料不随仓库发布。

C485517 的 [TI 手册](https://datasheet.lcsc.com/datasheet/pdf/edd4724bddb84d5511fcf6af443cafd0.pdf?productCode=C485517) 第 3 页 DBV 封装脚序为 IN、GND、EN、NC、OUT。该次文件 SHA-256 为 `ec949967cbd904e146110f47f36217fc022aa3b8c02b463c52fb7d779d33cd4b`。示例 J1 采用参考 H2 同款排针作为测试接口。标称容量、位置和连接关系仍需结合手册、直流偏压、负载和热条件复核。

本轮未进行仿真、实板上电、EMC、结构装配或制造验证。所需运行证据在各次输出目录，历史报告不会自动更新。
