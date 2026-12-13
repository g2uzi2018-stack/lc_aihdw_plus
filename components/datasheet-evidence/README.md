# datasheet-evidence

来源为 [AIHDW 的独立手册组件](https://github.com/g2uzi2018-stack/aihdw/tree/b0c4700aa1c92af5f4d63fb92174eaa48f6df211/units/datasheet-evidence)。本仓库的 CLI 另支持直接输入立创编号。

在仓库根目录使用 Python 3.12 或以上版本运行：

```sh
python -m pip install ./components/datasheet-evidence
datasheet-evidence extract C9120 "external circuits" --max-pages 2
```

输出含 PDF 指纹、原始页码与摘录，供规则作者核对来源。整份扫描件若没有文字层，组件会明确报告无法抽取文本；需要 OCR 的页面交由上游单独处理。关键词无命中也可能是撰写用词、表格或嵌图所致。

在主仓库可直接执行 `uv run --frozen python -m aihdw_datasheet_evidence extract C485517 "pin functions"`。退出码 0 表示存在匹配，3 表示 `no_match`，2 表示运行失败。matched_terms 只列出摘录窗口内的命中，EN 等短英文引脚名按词匹配。关键词命中仍需核对芯片变体和封装。

独立的数据手册下载与 PDF 证据工具单元，面向 Agent 提供：

1. 根据 URL 或 LCSC 产品页解析出与器件身份绑定的 PDF；
2. 校验 HTTPS/公网目标，拒绝重定向，并检查响应体完整性、大小、PDF 签名和 `%%EOF`；
3. 用 PyMuPDF 在页数和摘录长度边界内提取关键词证据。

本单元不包含 OCR、LLM、PinKnowledge 业务或数据手册发布写入。

## Python API

```python
from aihdw_datasheet_evidence import (
    DatasheetEvidenceProvider, DatasheetDownloader, MemoryPdfCache,
    fetch_and_extract,
)

downloader = DatasheetDownloader(cache=MemoryPdfCache(), max_attempts=3)
result = DatasheetEvidenceProvider(downloader, max_pages=3).fetch_and_extract(
    "https://datasheet.example/part_C12345.pdf",
    ["logic voltage", "operating temperature"],
    lcsc_id="C12345",
)
print(result.document.content_sha256)
```

`fetch_and_extract` 和 `DatasheetEvidenceProvider.fetch_and_extract` 只下载一次；
同一份已经验证的 bytes 同时用于 SHA-256、结构检查和关键词证据，避免下载内容
漂移。需要离线测试时，可将 `DatasheetEvidenceProvider` 的第一个参数替换为
`(url) -> bytes` 的 fake，或直接调用 `extract_evidence_from_bytes`。

主要入口：

- `fetch_datasheet`：返回含 bytes、解析后 URL、内容类型和 SHA-256 的文档对象；
- `download_datasheet`：兼容式返回 bytes，失败返回 `None`；
- `select_lcsc_datasheet_candidate`：离线选择与 LCSC ID 精确绑定的产品页 PDF；
- `validate_pdf_bytes`：独立执行大小、HTML、签名和 EOF 校验；
- `extract_evidence_from_bytes`：只处理调用方已经取得的 bytes。

显式传入 lcsc_id 时，URL 也须包含匹配的 productCode 或文件名末尾的商品编号。直链仅检查 URL 字段，不能据此证明文件来自立创或内容可信。需要立创来源时请直接给 C 编号，走受信域名解析。普通厂商 PDF 不带立创编号时请省略该参数，另核对型号。新缓存条目不存原 URL，升级前创建的 SQLite 数据库不会自动清理历史字段。

## 缓存和边界

默认使用 `MemoryPdfCache`，不创建或写入文件；`NullPdfCache` 可强制完全不缓存。
只有显式传入 `SqlitePdfCache(".../catalog.sqlite3")` 才会创建 SQLite 文件，缓存
只含 URL 哈希、PDF bytes 和时间戳，提供 `get_cached_pdf`、`cache_pdf`、
`delete_cached_pdf` 三个操作。模块导入不会联网、读取 dotenv 或创建目录。

LCSC 产品页候选 URL 只接受 HTTPS、受信任的 `*.lcsc.com`、有效的
`productCode=C数字` 或 `_C数字.pdf` 身份；同等级候选若指向不同文档会失败关闭。
下载拒绝 localhost、`.local`、非公网字面 IP 和所有 HTTP 重定向，避免第二次请求
已经访问不可信目标后才做事后校验；调用方应提供最终、已验证的 HTTPS PDF URL。
诊断只保留 URL 哈希、去查询参数的安全 URL、HTTP 状态和异常类型，不保存查询参数
或凭据。

## CLI

```text
datasheet-evidence fetch URL [--lcsc-id C123]
datasheet-evidence hash URL [--lcsc-id C123]
datasheet-evidence extract URL TERM [TERM ...] [--priority-term TERM]
```

`--cache PATH` 是显式磁盘缓存开关；省略时使用内存缓存。正常结果为 JSON 写入
stdout，错误写入 stderr。网络请求只在执行上述命令或调用下载 API 时发生。
