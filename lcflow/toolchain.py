"""Pinned tools and the desktop bridge. Only touch sessions we opened."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ".eda"
SCRIPTS = TOOLS / "skills/easyeda-eprj3/scripts"
LOCK = json.loads((ROOT / "eda-lock.json").read_text(encoding="utf-8"))


def report_failure(log, output):
    """Summarize the first rule failures without truncating JSON in the middle of an issue."""
    try:
        data = json.loads(output)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    errors = data.get("errors")
    if isinstance(errors, int):
        errors = [e for e in data.get("findings", []) if e.get("level") == "error"]
    if not isinstance(errors, list) or not errors:
        return None
    sample = " / ".join(
        f"{e.get('id') or e.get('code')} {e.get('msg')}" for e in errors[:3] if isinstance(e, dict)
    )
    return f"{log.name} 共 {len(errors)} 条错误。{sample}"


def run(*args, stdin=None, log=None, timeout=180, cwd=ROOT):
    result = subprocess.run(
        args,
        input=stdin,
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        timeout=timeout,
    )
    is_report = log and log.suffix == ".json" and "--json" in args
    if log:
        log.write_text(result.stdout if is_report else result.stdout + result.stderr, encoding="utf-8")
    if result.returncode:
        summary = report_failure(log, result.stdout) if is_report else None
        raise RuntimeError(
            summary or (result.stderr or result.stdout or f"{args[0]} exit {result.returncode}")[-2000:]
        )
    return result.stdout.strip()


def fetch_revision(temp, sha):
    """Retry only the idempotent network step, never a write to a live project."""
    for attempt in range(3):
        try:
            run("git", "-C", temp, "fetch", "--depth=1", "origin", sha, timeout=90)
            return
        except (RuntimeError, subprocess.TimeoutExpired):
            if attempt == 2:
                raise
            time.sleep(2**attempt)


def check_tools(install=False, *, extras=False):
    """Only the EPRJ3 scripts are on the drawing path. Other clones are references."""
    checked = {}
    for folder, (repo, sha) in LOCK.items():
        dest = TOOLS / folder
        if not extras and dest != SCRIPTS.parent:
            continue
        if not dest.exists() and install:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dest.parent) as stage:
                temp = Path(stage) / "checkout"
                run("git", "init", "-q", temp)
                url = f"https://github.com/easyeda/{repo}.git"
                run("git", "-C", temp, "remote", "add", "origin", url)
                fetch_revision(temp, sha)
                run("git", "-C", temp, "checkout", "-q", "--detach", sha)
                temp.rename(dest)
        if not (dest / ".git").exists():
            raise RuntimeError(f"缺少 {folder}，先运行 python -m lcflow setup")
        if run("git", "-C", dest, "rev-parse", "HEAD") != sha or run(
            "git", "-C", dest, "status", "--porcelain", "--untracked-files=no"
        ):
            raise RuntimeError(f"{folder} 版本偏离或已有修改，保留原目录，请移出 .eda 后重新 setup")
        checked[repo] = sha
    if "easyeda-eprj3-skill" not in checked:
        raise RuntimeError("eda-lock.json 缺少官方工程工具 easyeda-eprj3-skill")
    return checked


def executable():
    path = (
        os.getenv("LCEDA_PRO_CLI")
        or os.getenv("EASYEDA_PRO_CLI")
        or shutil.which("lceda-pro")
        or shutil.which("easyeda-pro")
    )
    if not path:
        for folder in ("lceda-pro", "easyeda-pro"):
            file = Path(os.getenv("ProgramFiles", "C:/Program Files")) / folder / f"{folder}.exe"
            if file.is_file():
                path = str(file)
                break
    if not path or not shutil.which(path):
        raise RuntimeError("找不到桌面专业版，请设置 LCEDA_PRO_CLI 到可执行文件")
    return str(Path(shutil.which(path)).resolve())


def envelope(out):
    data = json.loads(out)
    if data.get("ok") is not True or data.get("value") is None:
        raise RuntimeError(f"EDA 调用失败 {str(data.get('error', data))[:1500]}")
    return data["value"]


def cli(*args, stdin=None, timeout=120):
    return envelope(run(executable(), *args, stdin=stdin, timeout=timeout, cwd=TOOLS))


@contextmanager
def session(index=None):
    args = ["--path", str(index.resolve())] if index else []
    opened = cli("open", *args, "--headless", "true")
    if not opened.get("sessionId"):
        raise RuntimeError("客户端未返回有效会话 ID")
    sid = str(opened["sessionId"])
    try:
        if opened.get("headless") is not True:
            raise RuntimeError(f"无法确认独立无头会话 {sid}")
        yield sid
    finally:
        primary = sys.exception()
        try:
            closed = cli("session", "close", "--session", sid, "--destroy", "true")
            if closed.get("status") != "closed":
                raise RuntimeError(f"会话未关闭 {sid}")
        except Exception as close_error:
            if primary is None:
                raise
            print(f"另有会话 {sid} 关闭失败 {close_error}", file=sys.stderr)


def doctor():
    pinned = check_tools()
    node = run("node", "--version")
    if int(node.lstrip("v").split(".")[0]) < 18:
        raise RuntimeError("生成脚本需要 Node.js 18+")
    # A cold 2.2.11 requireCli() calls editorVersion without a binary path.
    if cli("doctor").get("connected") is not True:
        with session():
            pass
    state = cli("doctor")
    version = state.get("bridgeVersion") or ""
    match = re.match(r"^(\d+)\.(\d+)\.(\d+)", version)
    if (
        not match
        or tuple(map(int, match.groups())) < (4, 1, 94)
        or state.get("connected") is not True
        or state.get("versionMatch") is not True
    ):
        raise RuntimeError(f"需要同版本运行中的 4.1.94+ 桌面桥接，实测 {state}")
    os.environ["LCEDA_PRO_CLI"] = executable()
    return {"client": executable(), "version": version, "node": node, "tools": pinned}


def invoke(index, **options):
    source = Path(__file__).with_name("client.js").read_text(encoding="utf-8")
    source += "\nreturn await inspectProject(" + json.dumps(options) + ");"
    with session(index) as sid:
        return cli(
            "invoke",
            "--session",
            sid,
            "--code-file",
            "-",
            "--timeout",
            "360000",
            stdin=source,
            timeout=385,
        )


def skill(script, *args, log=None):
    return run("node", SCRIPTS / script, *args, timeout=900, log=log, cwd=TOOLS)


def catalog(codes):
    """Never let the package's name-search fallback stand in for an exact C-code."""
    result = {}
    with tempfile.TemporaryDirectory(dir=TOOLS) as td:
        request = Path(td) / "request.json"
        for i in range(0, len(codes), 20):
            batch = codes[i : i + 20]
            request.write_text(
                json.dumps([{"key": code, "lcsc": code} for code in batch]), encoding="utf-8"
            )
            devices = envelope(skill("eda.js", "pins", "--batch", request))
            for d in devices:
                code = d["key"]
                if code not in batch or d.get("supplierId") != code or not d.get("name"):
                    raise ValueError(f"{code} 未精确解析到系统库器件 {d.get('error', '')}")
                pins = (d.get("symbol") or {}).get("pins")
                if not pins or not d.get("footprintName") or not d.get("footprint"):
                    raise ValueError(f"{code} 缺少符号引脚或封装")
                result[code] = {
                    "ic": d["name"],
                    "package": d["footprintName"],
                    "pins": {str(p["pinNumber"]): p.get("pinName", "") for p in pins},
                }
                if len(result[code]["pins"]) != len(pins):
                    raise ValueError(f"{code} 存在重复脚号，需单独审核")
    if set(result) != set(codes):
        raise ValueError("系统库返回的商品集合不完整")
    return result
