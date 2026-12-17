# LCFlow · 嘉立创 EDA 专业版 AI 电路工作流

在 Windows 上用 Codex 设计电路，在嘉立创 EDA 专业版中生成并复核工程。先把供电、器件、脚号、网络和关键约束写进设计文件，再用客户端重开工程，逐脚核对原理图与 PCB，输出截图、差异和规则检查结果。

[图文手册（浏览器打开，可打印为 PDF）](docs/manual.html) · [设计约定](docs/design-input.md) · [验收记录](docs/acceptance.md) · [项目 Skill](.agents/skills/lcflow/SKILL.md)

## 第一次运行

安装 Git、uv、Python 3.12、Node.js 20.17+ 和[立创专业版桌面客户端](https://lceda.cn/page/download)。先正常启动一次客户端并确认系统库可用。当前流程要求客户端与桥接版本一致，最低 4.1.94，本机测试为 4.1.105。

在仓库根目录打开 PowerShell。使用 Codex 时可以直接说

> 用 lcflow 按 examples/meter-ldo.json 生成独立的稳压板工程。核对器件和去耦要求，重开工程验收，给我原理图、PCB 截图和需要复核的问题。

手动运行时，首次先安装锁定的工具。已有工程请直接看[暂停与接手](#暂停与接手)。

```powershell
.\eda.cmd setup
if ($LASTEXITCODE) { throw '请先处理上面的安装错误' }
.\eda.cmd doctor
if ($LASTEXITCODE) { throw '请先检查客户端和工具版本' }
.\eda.cmd build examples/i2c.json
$board = .\eda.cmd build examples/meter-ldo.json | ConvertFrom-Json
if (-not $board.ok) { throw $board.error }
$board.out
.\eda.cmd verify examples/meter-ldo.json $board.project
```

构建和复核默认在 `runs/` 下新建目录。先看 `summary.json` 的 `ok`、`stage`、差异和警告，再看截图。已布线双层板要到 `board-checked` 且两端 DRC 通过、飞线为零。无铜板即使 `ok=true` 也只到 `placement-candidate`。

## 暂停与接手

**暂停前**　保存并关闭立创工程。在自己的硬件项目里保留完整设计 JSON、原始资料和选定的整次输出目录，包括 `project/` 内的 `.eprj3`、`sch/` 和 `pcb/`。记下工具提交号（`git rev-parse HEAD`）、采纳的版本、手改内容和下一步。Git 克隆只恢复工具和示例，`runs/`、`output/` 和本机依赖都被忽略。

**接手时**　新克隆先运行 `.\eda.cmd setup`。按交接记录选择版本，迁移后用当前路径，旧报告里的绝对路径可能已失效。下面以已布线的单页双层板为例，`verify` 会复制工程再检查。[历史样本位置和已知问题](docs/acceptance.md#历史样本)

```powershell
$d = 'D:\硬件项目\稳压板\已确认版本'  # 换成保存的输出目录
.\eda.cmd doctor
.\eda.cmd verify "$d\design.json" "$d\project" --diagnose
```

- 仅原理图去掉 `--diagnose`。无铜板按[局部布局](docs/board-review.md#局部布局)复核。重查 BOM 时需再次传入 `--bom` 和适用的 `--subset`。
- `layout` 的新坐标在 `place.json`，先把采纳的坐标写入新版设计的 `pcb.place`。`route` 的实际走线见 `routing.json`。两者均保留输入 `original.json`。复核用的 `design.json` 可能省略图线，不能保证能重建手改工程。
- 失败时查看新报告的 `error`、`differences` 和 `nativeFailures`。若客户端超时，按[诊断入口](docs/design-input.md#诊断入口)确认本次会话结束后再换新目录重试。

## 按任务选入口

|任务|从项目根目录运行|
|---|---|
|整理中文 BOM、预览参考原理图| `.\eda.cmd intake "题目目录"`。目录内直接放一份单工作表 `.xlsx`，文件名含“原理图”的 PDF 才生成预览。|
|核对系统库器件、封装和脚号| `.\eda.cmd catalog C485517 C15849` |
|核对手册原文与页码| `uv run --frozen python -m aihdw_datasheet_evidence extract C485517 "pin functions"` |
|按摆位展开符号脚和焊盘坐标| `.\eda.cmd geometry examples/meter-ldo.json` |
|[看图调整已有无铜双层板](docs/board-review.md#局部布局)，逐件核对摆位| `.\eda.cmd verify 摆位.json 工程目录`，设计中写 `"mode":"placed-only"` |
|预检设计约束与几何，PCB 需已声明走线| `.\eda.cmd plan examples/meter-ldo.json` |
|在独立无铜副本中试用官方布局，固定 J1| `.\eda.cmd layout examples/meter-ldo.json --fixed J1` |
|在新板上按给定摆位试用官方布线，导出候选并严格验收| `.\eda.cmd route examples/meter-ldo.json` |
|复核已有板的镜像、原生短接符、槽孔和实际走线| `.\eda.cmd verify 设计.json 工程目录 --diagnose` |
|核对参考 BOM 后构建| `.\eda.cmd build 设计.json --bom 物料表.xlsx`，只复现部分位号时加 `--subset` |

**日常分工**　AI 依据参考图、手册和工况选择器件并明确连接、摆位与走线。[官方工程脚本](https://github.com/easyeda/easyeda-eprj3-skill)生成工程并检查约束。[立创 CLI](https://prodocs.lceda.cn/storage/texts/api/guide/cli-for-ai.md) 和 API 负责系统库、编辑器操作与回读。LCFlow 管理版本、副本和报告，并对照客户端的两份网表与设计声明。

**已有板的局部调整**　先看板图和焊盘网络，AI 决定改哪里，用官方 `eda.js run --pcb` 精确调整工作副本。Computer Use 适合放大查看丝印和出线空间。把希望保留的变化写入新设计，保存关闭后用 `verify` 重开对照。无铜板只得到 `placement-candidate`。已有布线、异形板框、安装孔和客户端规则不会经 `build` 或 `layout` 自动继承。

**验证边界**　已实测单原理图、单 PCB、顶层系统库器件、唯一脚号和矩形双层小板。官方布局只产出候选。完整构建需要显式铜线。电源去耦和元件值按声明检查，实际载流、热、时序、回流、结构和投产仍需工程复核。

**保存后的走线**　`route` 与 `verify --diagnose` 在输出目录保存 `routing.json`。可将其中的 tracks、vias 放入新设计继续修改。候选即使零飞线也可能被本地 DRC 拒绝，须检查 `summary.json` 的 ok 和 stage。镜像和短接符的补充诊断不会把原生 ERC 失败改判为通过。详见[工具取舍与复查](docs/board-review.md)。

## 维护

默认仅安装 [锁定版本](eda-lock.json) 的 EPRJ3 工具。开发扩展或需要本地 API、CLI 参考资料时执行 `.\eda.cmd setup --extras`。已修改的官方仓库不会被覆盖。官方依赖、运行记录、临时目录及本地导出包均不提交。

```powershell
uv run --frozen python -m unittest discover -s tests
node --test tests/client.test.cjs
npm.cmd ci --ignore-scripts
npm.cmd run typecheck
# 下方测试会调用立创客户端和系统库，创建真实的临时工程
uv run --frozen python -m unittest discover -s tests -p live_examples.py -v
```
