# LCFlow · 嘉立创 EDA 专业版 AI 电路工作流

在 Windows 上用 Codex 设计电路，在嘉立创 EDA 专业版中生成并复核工程。先把供电、器件、脚号、网络和关键约束写进设计文件，再用客户端重开工程，逐脚核对原理图与 PCB，输出截图、差异和规则检查结果。

[图文手册（浏览器打开，可打印为 PDF）](docs/manual.html) · [设计约定](docs/design-input.md) · [PCB 复查](docs/board-review.md) · [项目 Skill](.agents/skills/lcflow/SKILL.md)

## 第一次运行

安装 Git、uv、Python 3.12、Node.js 和[立创专业版桌面客户端](https://lceda.cn/page/download)。Node.js 推荐 20.17+，`doctor` 检查的最低主版本为 18。先正常启动一次客户端并确认系统库可用。客户端与桥接版本须一致，最低 4.1.94，本机测试为 4.1.105。

在仓库根目录打开 PowerShell。使用 Codex 时可以直接说

> 用 lcflow 按 examples/meter-ldo.json 生成独立的稳压板工程。核对器件和去耦要求，重开工程验收，给我原理图、PCB 截图和需要复核的问题。

手动运行时，首次联网安装锁定的工具。已有工程请看[暂停与接手](#暂停与接手)。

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

构建和复核默认在 `runs/` 下新建目录。长期项目可用 `--out "D:\硬件项目\稳压板\v1"` 直接写入仓库外的新目录。`verify` 的输出必须在源工程目录之外。如果默认的 `runs/` 位于工程内，请用 `--out` 指向外部新目录。用命令返回的 `out` 定位本次报告，按[验收标准](#如何判断结果)复查。

## 暂停与接手

**暂停前**　保存并关闭立创工程。在自己的硬件项目里保留完整设计 JSON、原始资料和选定的整次输出目录，包括 `project/` 内的 `.eprj3`、`sch/` 和 `pcb/`。记下工具提交号（`git rev-parse HEAD`）、采纳的版本、手改内容和下一步。Git 克隆只恢复工具和示例，`runs/`、`output/` 和本机依赖都被忽略。

**接手时**　新克隆先运行 `.\eda.cmd setup`。按交接记录选择版本，迁移后用当前路径，旧报告里的绝对路径可能已失效。下面以已布线的单页双层板为例，`verify` 会复制工程再检查。

```powershell
$d = 'D:\硬件项目\稳压板\已确认版本'  # 换成保存的输出目录
.\eda.cmd doctor
.\eda.cmd verify "$d\design.json" "$d\project" --diagnose
```

- 仅原理图去掉 `--diagnose`。无铜板按[局部布局](docs/board-review.md#局部布局)复核。重查 BOM 时需再次传入 `--bom` 和适用的 `--subset`。
- `layout` 的新坐标在 `place.json`，先把采纳的坐标写入新版设计的 `pcb.place`。`route` 的实际走线见 `routing.json`。两者均保留输入 `original.json`。复核用的 `design.json` 可能省略图线，不能保证能重建手改工程。
- 失败时查看新报告的 `error`、`differences` 和 `nativeFailures`。若输出目录未创建或 `summary.json` 写入失败，查看命令输出的 JSON。若客户端超时，按[诊断入口](docs/design-input.md#诊断入口)确认本次会话结束后再换新目录重试。

## 按任务选入口

|任务|从项目根目录运行|
|---|---|
|整理中文 BOM、预览参考原理图| `.\eda.cmd intake "项目资料目录"`。目录内直接放一份单工作表 `.xlsx`，文件名含“原理图”的 PDF 才生成预览。|
|核对系统库器件、封装和脚号| `.\eda.cmd catalog C485517 C15849` |
|核对手册原文与页码| `uv run --frozen python -m aihdw_datasheet_evidence extract C485517 "pin functions"` |
|按摆位展开符号脚和焊盘坐标| `.\eda.cmd geometry examples/meter-ldo.json` |
|[看图调整已有无铜双层板](docs/board-review.md#局部布局)，逐件核对摆位| `.\eda.cmd verify 摆位.json 工程目录`，设计中写 `"mode":"placed-only"` |
|预检设计约束与几何，PCB 需已声明走线| `.\eda.cmd plan examples/meter-ldo.json` |
|在独立无铜副本中试用官方布局，固定 J1| `.\eda.cmd layout examples/meter-ldo.json --fixed J1` |
|在新板上按给定摆位试用官方布线，导出候选并严格验收| `.\eda.cmd route examples/meter-ldo.json` |
|复核已有板的镜像、原生短接符、槽孔和实际走线| `.\eda.cmd verify 设计.json 工程目录 --diagnose` |
|核对参考 BOM 后构建| `.\eda.cmd build 设计.json --bom 物料表.xlsx`，只复现部分位号时加 `--subset` |

## 如何判断结果

先查 `summary.json` 的 `ok`、`stage`、`differences` 和 `warnings`，再看截图。LCFlow 对照设计和客户端导出的逐脚网表，同时保留[官方工程脚本](https://github.com/easyeda/easyeda-eprj3-skill)和客户端各自的检查结果。

|任务|预期结果|
|---|---|
|I²C 原理图示例|`schematic-checked`，4 件、10 脚。只验收原理图。|
|稳压板示例|`board-checked`，两端 DRC 通过，零飞线。加 `--diagnose` 可在 routing.json 复核 27 段线和 2 个过孔。|
|无铜布局|`placement-candidate`，即使 `ok=true` 也只验收摆位。已有板按[局部布局](docs/board-review.md#局部布局)操作副本。|

新建板使用显式走线。自动布线即使零飞线也可能违反本地间距规则，见[结果有分歧时](docs/board-review.md#结果有分歧时)。实测范围为单原理图、顶层系统库器件、唯一脚号和矩形双层小板。载流、热、时序、回流、结构和制造仍需工程复核。

## 维护

默认仅安装[锁定版本](eda-lock.json)的 EPRJ3 工具。开发扩展或需要本地 API、CLI 参考资料时执行 `.\eda.cmd setup --extras`。若 EPRJ3 的提交与锁文件不同或已跟踪文件有改动，`setup` 和 `doctor` 都会报错并保留原目录。可将该工具目录移出 `.eda/` 后重新运行 `setup`。官方依赖、运行记录、临时目录及本地导出包均不提交。

```powershell
uv run --frozen python -m unittest discover -s tests
node --test tests/client.test.cjs
npm.cmd ci --ignore-scripts
npm.cmd run typecheck
# 下方测试会调用立创客户端和系统库，创建真实的临时工程
uv run --frozen python -m unittest discover -s tests -p live_examples.py -v
```
