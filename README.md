# 嘉立创 EDA 专业版 AI 绘图与配套工具

本仓库整理嘉立创 EDA 专业版（EasyEDA Pro）官方提供的 AI 绘图工具，记录如何用它们生成和编辑原理图、PCB，以及如何在客户端复核设计。使用中遇到官方流程覆盖不到的需求，再补充相应的外部工具、接入方法与验证记录。当前仓库内容为这份指南。

## 官方 AI 绘图工具

| 使用场景 | 工具和入口 |
| --- | --- |
| 让 AI 操作桌面编辑器 | 专业版桌面客户端内置 CLI 和 MCP，可编辑原理图与 PCB、查询 API 和导出设计数据。桌面客户端需 **4.1.70 或以上**。参见 [官方下载](https://lceda.cn/page/download)、[官方 CLI 说明](https://github.com/easyeda/easyeda-client-cli)和 [`easyeda-cli` Skill](https://github.com/easyeda/easyeda-cli-skill)。 |
| 由设计数据生成本地工程 | `easyeda-eprj3` 根据电路定义及 AI 明确给出的几何数据生成、编辑和检查 `.eprj3` 工程。脚本需 Node.js 18 或以上，使用该 Skill 的客户端桥接时需专业版 **4.1.94 或以上**。参见 [`easyeda-eprj3` Skill](https://github.com/easyeda/easyeda-eprj3-skill)和[客户端桥接要求](https://github.com/easyeda/easyeda-eprj3-skill/blob/main/docs/cli.md)。 |

直接生成工程和操作桌面编辑器都可以单独起步。需要接续时，用客户端打开生成的同一份工程，在编辑器中核对原理图连线、原理图与 PCB 网表及 PCB 设计规则。

### 其他官方入口

- 查阅扩展 API，或通过 Run API Gateway 和 WebSocket 桥接操作编辑器。参见 [`easyeda-api` Skill](https://github.com/easyeda/easyeda-api-skill)和依赖它的[原理图增强 Skill](https://github.com/easyeda/easyeda-enhanced-schematic-skill)。
- 本地生成或校验设计文件记录，或从网表审查原理图。参见[格式 Skill](https://github.com/easyeda/easyeda-format-skill)和[原理图审查 Skill](https://github.com/easyeda/easyeda-schematic-review-skill)。`easyeda-eprj3` 的不同版本有各自的配套要求，以所装版本的 `SKILL.md` 为准。
- 在编辑器内从已有模块库生成原理图片段，或辅助创建符号和封装。参见 [AI 复用模块放置](https://github.com/easyeda/eext-ai-reuse-block-placement)和 [AI 智能建库](https://github.com/easyeda/eext-ai-library-builder)。

## 连接桌面编辑器

1. 将客户端安装或升级到 **4.1.70 或以上**，再打开编辑器。Windows 用户可在 PowerShell 中替换下方路径，检查当前版本的帮助和本地桥接状态。参见[桌面客户端下载](https://lceda.cn/page/download)。

   ```powershell
   $eda = 'C:/实际安装目录/lceda-pro.exe'
   & $eda --help
   & $eda doctor
   ```

2. 使用 CLI 时，可让 AI 助手遵循[官方 For AI 指南](https://prodocs.lceda.cn/storage/texts/api/guide/cli-for-ai.md)，也可在助手中安装 [`easyeda-cli` Skill](https://github.com/easyeda/easyeda-cli-skill)。使用 MCP 时，将同一个可执行文件用 `--mcp stdio` 注册到实际运行 AI 助手的环境。在 Windows Codex 的 `config.toml` 中可以这样配置。

   ```toml
   [mcp_servers.lceda_pro]
   command = "C:/实际安装目录/lceda-pro.exe"
   args = ["--mcp", "stdio"]
   ```

3. 如使用 MCP，重启 AI 助手后确认工具可见。用一个临时本地工程验证创建、保存与重新打开。命令和 API 以本机帮助为准。

## 仿真与外部工具

嘉立创 EDA 专业版提供 Simulide 和 NGSpice 仿真。首次运行需要安装官方引擎，器件还需绑定适用的仿真模型。缺少器件模型时，也可参考官方的 SPICE 建模 Skill。参见[官方仿真教程](https://prodocs.lceda.cn/cn/simulation/quick-start/)和 [SPICE 建模 Skill](https://github.com/easyeda/spice-model-skill)。

实际遇到独立批量仿真、模型兼容等需求时，再评估外部工具。新增接入时记录它解决的问题、所需版本、输入与输出，以及一套能复现的验证步骤。
