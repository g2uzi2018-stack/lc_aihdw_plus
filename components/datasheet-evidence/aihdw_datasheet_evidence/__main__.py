"""命令行入口：``fetch``、``hash`` 和 ``extract``。"""

from __future__ import annotations

import argparse
import json
import re
import sys

from .cache import MemoryPdfCache, SqlitePdfCache
from .evidence import DatasheetEvidenceProvider
from .fetcher import DatasheetDownloader


def _configure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="安全下载并提取数据手册证据")
    parser.add_argument(
        "--cache",
        help="显式 SQLite PDF 缓存路径；省略时只使用内存缓存",
    )
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--attempts", type=int, default=3)
    parser.add_argument("--backoff", type=float, default=1.0)
    subparsers = parser.add_subparsers(dest="command", required=True)

    for name in ("fetch", "hash"):
        command = subparsers.add_parser(name, help="获取并校验 PDF（hash 只返回摘要）")
        command.add_argument("url", metavar="URL_OR_LCSC_ID")
        command.add_argument("--lcsc-id")

    extract = subparsers.add_parser("extract", help="获取 PDF 并提取关键词证据")
    extract.add_argument("url", metavar="URL_OR_LCSC_ID")
    extract.add_argument("terms", nargs="+")
    extract.add_argument("--priority-term", action="append", default=[])
    extract.add_argument("--lcsc-id")
    extract.add_argument("--max-pages", type=int, default=3)
    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdio()
    args = _parser().parse_args(argv)
    if re.fullmatch(r"C[0-9]+", args.url, re.IGNORECASE):
        args.url = f"https://www.lcsc.com/datasheet/{args.url.upper()}.pdf"
    cache = SqlitePdfCache(args.cache) if args.cache else MemoryPdfCache()
    downloader = DatasheetDownloader(
        cache=cache,
        timeout=args.timeout,
        max_attempts=args.attempts,
        backoff_seconds=args.backoff,
    )
    try:
        if args.command in {"fetch", "hash"}:
            document = downloader.fetch(args.url, lcsc_id=args.lcsc_id)
            payload = document.to_dict()
        else:
            result = DatasheetEvidenceProvider(
                downloader,
                max_pages=args.max_pages,
            ).fetch_and_extract(
                args.url,
                args.terms,
                priority_terms=args.priority_term,
                lcsc_id=args.lcsc_id,
            )
            payload = result.to_dict()
        if args.command == "extract":
            payload["status"] = "matched" if payload["evidence"] else "no_match"
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        if payload.get("status") == "no_match":
            return 3
        return 0
    except Exception as exc:  # noqa: BLE001 - CLI reports actionable stderr
        print(f"错误: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    finally:
        close = getattr(cache, "close", None)
        if callable(close):
            close()


if __name__ == "__main__":
    raise SystemExit(main())
