# LCFlow · 嘉立创 EDA 专业版 AI 电路工作流

在 Windows 上用 Codex 设计电路，在嘉立创 EDA 专业版中生成并复核工程。先把供电、器件、脚号、网络和关键约束写进设计文件，再用客户端重开工程，逐脚核对原理图与 PCB，输出截图、差异和规则检查结果。

[图文手册（浏览器打开，可打印为 PDF）](docs/manual.html) · [设计约定](docs/design-input.md) · [验收记录](docs/acceptance.md) · [项目 Skill](.agents/skills/lcflow/SKILL.md)

## 第一次运行

安装 Git、uv、Python 3.12、Node.js 20.17+ 和[立创专业版桌面客户端](https://lceda.cn/page/download)。先正常启动一次客户端并确认系统库可用。当前流程要求客户端与桥接版本一致，最低 4.1.94，本机测试为 4.1.105。

在仓库根目录打开 PowerShell，首次执行 `.\eda.cmd setup`。日常使用可在 Codex 中直接说

> 用 lcflow 按 examples/meter-ldo.json 生成独立的稳压板工程。核对器件和去耦要求，重开工程验收，给我原理图、PCB 截图和需要复核的问题。

也可以手动运行。以下代码用上一步实际返回的工程路径，适用于新克隆的仓库。

```powershell
.\eda.cmd doctor
.\eda.cmd build examples/i2c.json
$board = .\eda.cmd build examples/meter-ldo.json | ConvertFrom-Json
if (-not $board.ok) { throw $board.error }
$board.out
.\eda.cmd verify examples/meter-ldo.json $board.project
```

每次操作在 `runs/` 下新建目录。先看 `summary.json` 的阶段、差异、警告和实际执行的约束，再看截图。双层板要到 `board-checked` 且两端 DRC 通过、飞线为零。交付整个 `project/` 目录，保留其中的 `.eprj3` 索引、`sch/` 和 `pcb/`。

## 按任务选入口

|任务|从项目根目录运行|
|---|---|
|整理中文 BOM、预览参考原理图| `.\eda.cmd intake "题目目录"` |
|核对系统库器件、封装和脚号| `.\eda.cmd catalog C485517 C15849` |
|核对手册原文与页码| `uv run --frozen python -m aihdw_datasheet_evidence extract C485517 "pin functions"` |
|按摆位展开符号脚和焊盘坐标| `.\eda.cmd geometry examples/meter-ldo.json` |
|预检设计约束与几何，暂不建工程| `.\eda.cmd plan examples/meter-ldo.json` |
|在独立无铜副本中试用官方布局，固定 J1| `.\eda.cmd layout examples/meter-ldo.json --fixed J1` |
|核对参考 BOM 后构建| `.\eda.cmd build 设计.json --bom 物料表.xlsx`，只复现部分位号时加 `--subset` |

**日常分工**　AI 依据参考图、手册和工况选择器件并明确连接、摆位与走线。[官方工程脚本](https://github.com/easyeda/easyeda-eprj3-skill)生成工程并检查约束。[立创 CLI](https://prodocs.lceda.cn/storage/texts/api/guide/cli-for-ai.md) 和 API 负责系统库、编辑器操作与回读。LCFlow 管理版本、副本和报告，并对照客户端的两份网表与设计声明。

**界面操作**　优先看导出的截图。丝印遮挡、局部走线、只有界面提供的操作，可让 Computer Use 在工作副本中放大复核或调整。保存后用 `verify` 验证磁盘副本。此时可省去原理图导线和 PCB 走线坐标，仍需提供位号、料号、脚号网络和 PCB 摆位。重新 `build` 只使用设计文件，不能保留未写回的手工修改。

**验证边界**　已实测单原理图、单 PCB、顶层系统库器件、唯一脚号和矩形双层小板。官方布局只产出候选。完整构建需要显式铜线。电源去耦和元件值按声明检查，实际载流、热、时序、回流、结构和投产仍需工程复核。

## 维护

默认仅安装 [锁定版本](eda-lock.json) 的 EPRJ3 工具。开发扩展或需要本地 API、CLI 参考资料时执行 `.\eda.cmd setup --extras`。已修改的官方仓库不会被覆盖。官方依赖、运行记录、临时目录及本地导出包均不提交。

```powershell
uv run --frozen python -m unittest discover -s tests
npm.cmd ci --ignore-scripts
npm.cmd run typecheck
# 下方测试会调用立创客户端和系统库，创建真实的临时工程
uv run --frozen python -m unittest discover -s tests -p live_examples.py -v
```
