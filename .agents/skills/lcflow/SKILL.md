---
name: lcflow
description: 在当前项目中基于嘉立创 EDA 专业版设计、生成或复核原理图和 PCB。用于中文 BOM、参考图、立创器件选型、布局布线、已有工程验收、网表与 DRC。
---

# 立创电路工作流

在仓库根目录读 README，使用 `.\eda.cmd` 运行命令。首次执行 `setup`，之后用 `doctor` 诊断。工程脚本在 `.eda/skills/easyeda-eprj3/`。按需查本机 `lceda-pro doc api --class-name ... --method-name ...`。只有需要开发扩展或本地参考文档时才运行 `setup --extras`。

1. 明确供电、负载、接口电平、机械边界、固定件、工艺和交付范围。记录可撤销假设。已有工程先保存，保留原件，只在工作副本操作。不要在编辑器打开工程时从磁盘同时改写，也不要对用户工程用 `--force`。
2. 有资料先用 `intake "目录"`，查看原理图预览和未解析物料。用 `catalog C编号 ...` 获取实际型号、封装和脚号。用 `uv run --frozen python -m aihdw_datasheet_evidence extract C编号 "Pin Functions" "Typical Application"` 核对手册版本、脚号、极性和外围要求。关键词未命中时另查原文。不能从 BOM 推导连线。
3. 按 [设计约定](../../../docs/design-input.md) 和 examples 写设计 JSON。关键脚号、网络和元件值注明依据。用 `powers` 和有依据的 `expect` 表达去耦、标称值等约束，避免仅从已画的图反推要求。未用脚写 NC。仅原理图写 `"pcb": false`。
4. 用 `geometry 设计.json` 获取 sheetAt 和 boardAt，按实际坐标绘制。旋转或移动后重算。原理图正交走线、支路显式拆点。PCB 优先固定机械件、去耦与回流。可用 `layout 设计.json --fixed J1` 获取无铜候选。接受摆位后写回新设计、重算几何、重新布线。
5. 需要预检时运行 `plan 设计.json`。完整生成用 `build 设计.json`，明确给出导线和铜线。可加 `--bom 物料表.xlsx`，只抽取局部时加 `--subset`。每次使用新输出目录。
6. 已有工程或人工改图用 `verify 设计.json 工程目录`，可省略 sch、tracks 和 vias，保留 PCB 摆位与规则。优先读数据及截图，界面独有的操作或局部视觉复核再用 Computer Use。保存后重验。手改内容不会自动回写设计文件。
7. 核对 summary.json 的 stage、intentChecks、warnings 和 differences，查看客户端截图、网表、ERC、严格 DRC 及飞线。遇到间距分歧，对照 summary.json 的 spacing、client.json 的 pcb.spacing 和 drc.json，回到立创量测。禁止为过检放宽规则。区分布局候选、仅原理图和已布线板。交付整个 project 目录、设计、依据、报告和未验项。板框、结构、额定工况、热、时序和制造仍需工程复核。
