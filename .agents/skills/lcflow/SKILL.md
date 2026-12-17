---
name: lcflow
description: 基于嘉立创 EDA 专业版设计、局部调整或复核原理图和 PCB。用于中文 BOM、器件选型、看图摆位、去耦布局对照、布线、网表和 DRC。
---

# 立创电路工作流

从仓库根目录运行 `.\eda.cmd`。首次 `setup`，日常 `doctor`。见 [README](../../../README.md) 和[设计约定](../../../docs/design-input.md)。接口以本机 `lceda-pro doc api --class-name 类名 --method-name 方法名` 为准。

接续旧任务时，先按[暂停与接手](../../../README.md#暂停与接手)定位已采纳的设计、完整工程和报告，再用 `verify` 建立对照。不要按目录时间猜版本。`build` 会新建工程，不能恢复手改成果。仅有仓库时可跑两个示例，历史练习需另取[本机样本](../../../docs/acceptance.md#历史样本)。

## 已有板或局部布局

1. 明确要改善的引脚对、工况、固定件和规则。保存并关闭工程，保留原件。已有布线默认保留。只在独立副本操作，不用 `--force`。
2. **观察**　用 `verify 设计.json 工程目录` 看 pcb.png、client.json 中的网表、位姿、锁定和飞线。已有无铜双层板在 pcb 下明确写 `"mode":"placed-only"`，保留全部 place 和规则。按[局部操作示例](../../../docs/board-review.md#局部布局)读取实际焊盘与包围框。比较同网焊盘中心距，同时看地端、邻脚出线和丝印。
3. **调整**　AI 看图决定位置。用官方 `eda.js run --pcb` 调用 `pcb_PrimitiveComponent.modify`，按需调位号。检查保存结果，把预期改动写入新版设计。局部遮挡不清时用 Computer Use 放大、切换飞线显示，复核后恢复显示。
4. **重开**　再次 `verify`。对比全板位姿、锁定、机械孔、规则和目标焊盘，注明收益与代价。无铜结果只到 `placement-candidate`。单页双层板需查走线、镜像、短接符或槽孔时加 `--diagnose`。保留原始 ERC、DRC 和 differences，禁止忽略差异或放宽规则。

## 新设计与布线

- 有单表 XLSX 时用 `intake "资料目录"`，每目录一份。只有 PDF 时直接查原图。用 `catalog C编号` 和 `uv run --frozen python -m aihdw_datasheet_evidence extract C编号 "Pin Functions"` 核对型号、脚号、极性及外围要求，未命中时查原文。不能从 BOM 推导连线。按 examples 写设计、powers 和有依据的 expect，未用脚写 NC，仅原理图写 `"pcb": false`。
- `geometry 设计.json` 展开 sheetAt 和 boardAt，移动或旋转后重算。原理图正交走线，支路显式拆点。PCB 先定机械位置和关键回路。仅需全新自动摆位候选时用 `layout 设计.json --fixed J1`。
- 仅原理图或 PCB 已写好显式走线时用 `plan 设计.json` 预检，再 `build 设计.json`。试用 `route` 会按给定摆位新建双层板。检查 routing.json 和关键路径，已布线板须到 `board-checked`、零飞线。交付完整工程、设计、依据、报告、未验项和下一步，回流、热、结构和制造仍需工程复核。
