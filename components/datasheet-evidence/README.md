# 数据手册查询

基于 [AIHDW 的独立手册组件](https://github.com/g2uzi2018-stack/aihdw/tree/b0c4700aa1c92af5f4d63fb92174eaa48f6df211/units/datasheet-evidence)。从 LCFlow 根目录运行，支持立创商品编号或 HTTPS 直链。

```powershell
uv run --frozen python -m aihdw_datasheet_evidence extract C485517 "Pin Functions" --max-pages 1
```

按 `page` 回原文核对型号、封装、引脚和工况。`matched_terms` 只列出完整落在 `excerpt` 内的命中。EN 等短脚名按原页词界匹配，截断的 ENABLE 不算 EN。`content_sha256` 标识同一次下载的 PDF。退出码 0 表示查询成功，3 表示关键词未命中，2 表示失败。扫描件、嵌图和表格需直接查看原文。

- `fetch` 和 `hash` 均返回文档元数据和指纹。默认只用内存缓存，在子命令前加 `--cache 路径` 可启用 SQLite。
- `extract` 要求响应未声明内容类型或声明为 `application/pdf`。明确冲突的响应不写入缓存。旧缓存只有 PDF 字节，无法还原响应类型，需复核时可省略 `--cache` 重新查询。
- 按 C 编号查询时核对立创来源和商品身份。候选链接的路径须以 `.pdf` 结尾，排除带 RoHS、REACH 等合规标记的文件。直链请给最终 PDF 地址，下载器拒绝重定向。若另传 `--lcsc-id`，URL 需包含匹配的 productCode，或使用 `C123.pdf`、`型号_C123.pdf` 这样的文件名。仍需自行确认来源。
- Python 调用可用 `aihdw_datasheet_evidence.fetch_and_extract` 一次获取文档与摘录，已有 PDF 字节时用 `extract_evidence_from_bytes`。
