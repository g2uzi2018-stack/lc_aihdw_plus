"""Run from the repository root with uv run --frozen python -m lcflow."""

import argparse
import base64
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import checks
from .bom import CODE, compare_bom, intake, read_bom
from .diagnostics import diagnose
from .toolchain import ROOT, catalog, check_tools, doctor, invoke, skill


def dump(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def snapshot(project):
    return {
        p.relative_to(project).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(project.rglob("*"))
        if p.is_file()
    }


def index_of(project):
    files = list(project.glob("*.eprj3"))
    if len(files) != 1:
        raise ValueError("项目目录需要唯一一个 .eprj3 索引")
    return files[0]


def prepare_copy(source, project):
    if source.is_file():
        if source.suffix.lower() != ".eprj3":
            raise ValueError("仅支持 .eprj3 文件夹工程")
        source = source.parent
    index_of(source)
    if project.is_relative_to(source):
        raise ValueError("输出目录不能在被校验的工程内")
    before = snapshot(source)
    shutil.copytree(source, project)
    if before != snapshot(project) or before != snapshot(source):
        raise RuntimeError("复制过程中工程发生变化，请保存后重试")


def local_checks(design, dest, summary, placement):
    """Collect independent native results even when ERC exits nonzero."""
    args = ["--dir", dest / "project", "--design", dest / "design.json", "--json"]
    pcb = design["pcb"] is not False
    failures = []
    try:
        erc = json.loads(skill("erc.js", *args, *([] if pcb else ["--no-pcb"]), log=dest / "erc.json"))
        summary["warnings"].extend(erc["warnings"])
        if erc["errors"] != []:
            failures.append("ERC 失败")
    except RuntimeError as exc:
        failures.append(str(exc))
    except (ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        failures.append(f"erc.json 检查未完成 {exc}")
    if not pcb:
        return failures
    log = dest / ("placement-drc.json" if placement else "drc.json")
    options = ["--placed-only"] if placement else ["--routed"]
    if not placement and "bottomPlane" in design:
        options.extend(["--pour-net", design["bottomPlane"]["net"]])
    try:
        drc = json.loads(skill("drc.js", *args, *options, log=log))
        if placement:
            checks.check_placement(drc)
            summary["skipped"] = drc["skipped"]
        else:
            if (
                drc["mode"] != "routed"
                or drc["errors"] != 0
                or drc["skipped"]
                or not drc["counts"]["tracks"]
            ):
                failures.append("本地 routed DRC 不完整或失败")
            summary["copper"] = drc["counts"]
        summary["warnings"].extend(drc["findings"])
    except RuntimeError as exc:
        failures.append(str(exc))
    except (ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
        failures.append(f"{log.name} 检查未通过或未完成 {exc}")
    return failures


def verify(design, dest, summary, fixed=None, *, diagnostics=False):
    project = dest / "project"
    pcb = design["pcb"] is not False
    placement = checks.is_placement(design)
    capture = placement or diagnostics or summary["command"] == "route"
    export = invoke(index_of(project), pcb=pcb, images=True, capture=capture)
    images = export.pop("images")
    dump(dest / "client.json", export)
    if len(images) < 1 + int(pcb):
        raise RuntimeError("客户端未返回完整截图")
    for i, data in enumerate(images, 1):
        name = "pcb.png" if pcb and i == len(images) else f"sheet-{i}.png"
        content = base64.b64decode(data, validate=True)
        if not content.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError(f"客户端返回的 {name} 不是 PNG")
        (dest / name).write_bytes(content)
    issues, bom = checks.compare(design, export, fixed=fixed)
    dump(dest / "bom.json", bom)
    summary["differences"] = issues
    summary["parts"] = len(bom)
    summary["pins"] = sum(len(p["pins"]) for p in design["parts"])
    summary["clientDrc"] = {k: export[k]["passed"] for k in ("sch", "pcb") if k in export}
    if pcb:
        spacing = export["pcb"]["spacing"]
        summary["pcbDrc"] = {k: export["pcb"]["drc"].get(k) for k in ("state", "totalCount", "failedItems")}
        summary["spacing"] = {
            "clientPreset": spacing.get("preset"),
            "localClearanceMil": design["pcb"].get("rules", {}).get("clearance", 10),
        }
        if not spacing.get("rules"):
            summary["warnings"].append("未取得客户端间距矩阵，需在立创中核对实际规则。")
        rats = export["pcb"]["ratlines"]
        summary["ratlines"] = rats.get("total", len(rats["items"]) if not rats["hasMore"] else None)
    summary["project"] = str(index_of(project))
    summary["sha256"] = snapshot(project)
    failures = local_checks(design, dest, summary, placement)
    if failures:
        summary["nativeFailures"] = failures
    if capture:
        data = export["pcb"]["routing"]
        dump(dest / "routing.json", data)
        summary["routing"] = {k: len(data[k]) for k in ("tracks", "vias")}
        nets = {n for part in design["parts"] for n in part["pins"].values()} - {"NC"}
        issues.extend(checks.compare_routing(design["pcb"], data, design_nets=nets))
    if diagnostics:
        try:
            report = diagnose(project, design)
        except (ValueError, KeyError, TypeError) as exc:
            report = {"errors": [f"磁盘诊断未完成 {exc}"]}
            summary["diagnostics"] = {"errors": 1, "incomplete": True}
        else:
            summary["diagnostics"] = {
                key: len(report[key]) for key in ("pins", "mirrors", "shorts", "slots", "errors")
            }
            summary["diagnostics"]["pads"] = report["pads"]
        dump(dest / "diagnostics.json", report)
        issues.extend(report["errors"])
    if issues or failures:
        raise ValueError(" / ".join(failures + issues[:6]))
    if placement:
        summary["warnings"].append("仅供布线前评估。未验收 PCB 连通性，完整 DRC 见 client.json。")
        summary["stage"] = "placement-candidate"
        dump(
            dest / "place.json",
            {p["ref"]: [p["x"], p["y"], round(p["angle"], 6) % 360] for p in export["placements"]},
        )
    else:
        summary["stage"] = "board-checked" if pcb else "schematic-checked"


def record_intent(result, summary):
    """Expose the official checks that actually ran, including any unverified claims."""
    summary["intentChecks"] = result["checks"]
    summary["warnings"].extend(result["warnings"])
    if result["errors"]:
        raise ValueError("设计意图不符 " + " / ".join(e["msg"] for e in result["errors"]))


def circuit(args, dest, summary):
    design = checks.read_json(args.design)
    geometry = args.command == "geometry"
    layout = args.command == "layout"
    route = args.command == "route"
    if route:
        dump(dest / "original.json", design)
        if checks.is_placement(design):
            design["pcb"]["mode"] = "routed"
    checks.validate(design, geometry=geometry or layout, verify=args.command == "verify" or route)
    board = design.get("board", {})
    if args.command == "verify" and args.diagnose and (
        design["pcb"] is False or not isinstance(board, dict) or board.get("layers", 2) != 2
    ):
        raise ValueError("--diagnose 需要双层 PCB")
    if route:
        if (not design.get("sch", {}).get("wires") or not design["pcb"]
                or not isinstance(board, dict) or not {"width", "height"} <= board.keys()
                or board.get("layers", 2) != 2):
            raise ValueError("自动布线需要原理图导线、双层板尺寸和完整摆位")
        # The verification contract must not claim the input's old copper.
        for field in ("tracks", "vias"):
            design["pcb"].pop(field, None)
        summary["warnings"].append("布线候选从无铜摆位开始，不使用输入的 tracks 和 vias。")
    if layout:
        if not design["pcb"] or set(args.fixed) - design["pcb"]["place"].keys():
            raise ValueError("自动布局需要起始摆放，固定件必须存在")
        dump(dest / "original.json", design)
        # Never run layout over pre-existing copper. Build a new un-routed seed.
        design.pop("bottomPlane", None)
        design.pop("silk", None)
        design["pcb"] = {
            "mode": "placed-only",
            "place": design["pcb"]["place"],
            "rules": design["pcb"].get("rules", {}),
        }
    spec = dest / "design.json"
    dump(spec, design)
    summary["designSha256"] = hashlib.sha256(spec.read_bytes()).hexdigest()
    if args.subset and not args.bom:
        raise ValueError("--subset 需要同时提供 --bom")
    if args.bom:
        data = read_bom(args.bom) if args.bom.suffix.lower() == ".xlsx" else checks.read_json(args.bom)
        match = compare_bom(design, data, args.subset)
        dump(dest / "bom-match.json", match)
        summary["warnings"].extend(match["warnings"])
        summary["bomScope"] = match["scope"]
    summary["environment"] = doctor()
    project = dest / "project"
    # build.js already runs intent when building. Its library-backed --plan exits early.
    if args.command in ("plan", "verify"):
        result = skill("intent.js", "--design", spec, "--json", log=dest / "intent.json")
        record_intent(json.loads(result), summary)
    if args.command == "verify":
        prepare_copy(args.source.resolve(), project)
        verify(design, dest, summary, diagnostics=args.diagnose)
        return

    library = catalog(sorted({p["lcsc"] for p in design["parts"]}))
    dump(dest / "library.json", library)
    checks.match_library(design, library)
    if route:
        spec = dest / "seed.json"
        dump(spec, {**design, "pcb": {**design["pcb"], "mode": "placed-only"}})
    common = ["--design", spec, "--dir", project]
    if geometry:
        data = json.loads(skill("build.js", *common, "--geometry"))
        dump(dest / "geometry.json", data)
        summary["stage"] = "geometry-only"
        return
    if args.command == "plan":
        skill("build.js", *common, "--plan", log=dest / "plan.log")
        summary["stage"] = "plan-only"
        return

    skill("build.js", *common, "--report", dest / "build.json", log=dest / "build.log")
    report = checks.read_json(dest / "build.json")
    if "expect" in design or any(p.get("polarity") or p.get("roles") for p in design["parts"]):
        record_intent(report["intent"], summary)
    checks.check_build(report, not (layout or route) and design["pcb"] is not False)
    summary["warnings"].extend(report["validate"]["warnings"] + report["lint"]["findings"])
    if layout or route:
        checks.check_placement(report["drc"])
        job = {"fixed": args.fixed} if layout else {"route": True}
        status = invoke(index_of(project), pcb=True, **job)
        dump(dest / f"{args.command}-job.json", status)
        if status.get("state") != "completed" or status.get("partial"):
            raise ValueError("自动布局或布线未完整结束")
    if layout:
        verify(design, dest, summary, fixed=set(args.fixed))
        return
    if design.get("bottomPlane") or design.get("silk"):
        options = {}
        if "bottomPlane" in design:
            board = design["board"]
            options["plane"] = dict(design["bottomPlane"], width=board["width"], height=board["height"])
        if "silk" in design:
            options["silk"] = design["silk"]
        post = invoke(index_of(project), pcb=True, **options)
        dump(dest / "finish.json", post)
        if post.get("saved") is not True:
            raise ValueError("客户端未确认保存")
    verify(design, dest, summary)


def parser():
    p = argparse.ArgumentParser(prog="lcflow", description="嘉立创 EDA 专业版项目工作流")
    sub = p.add_subparsers(dest="command", required=True)
    setup = sub.add_parser("setup", help="安装并核对固定版本的官方 EPRJ3 工具")
    setup.add_argument("--extras", action="store_true", help="同时安装 CLI、API 参考 Skill 与扩展 SDK")
    sub.add_parser("doctor", help="核对依赖与客户端桥接，必要时启动客户端")
    sub.add_parser("catalog", help="精确查询系统库料号、封装和引脚").add_argument("codes", nargs="+")
    for name, help_text in [
        ("intake", "读取中文 BOM 或项目资料目录"),
        ("geometry", "查询真实符号引脚和焊盘坐标"),
        ("plan", "预检几何与网络，不生成工程"),
        ("layout", "从全新无铜副本获取官方自动布局候选"),
        ("route", "按给定摆位新建无铜双层板，调用官方自动布线并严格复核"),
        ("build", "生成全新工程并重开验收"),
        ("verify", "复制已有工程，逐脚复查布线板或显式声明的 placed-only 摆位"),
    ]:
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("source" if name == "intake" else "design", type=Path)
        if name != "intake":
            cmd.add_argument("--bom", type=Path, help="参考 .xlsx 或 intake.json，按位号与商品编号核对")
            cmd.add_argument("--subset", action="store_true", help="允许只取 BOM 中的一部分")
        if name == "verify":
            cmd.add_argument("source", type=Path)
            cmd.add_argument("--diagnose", action="store_true", help="补查命名端点、镜像、短接、焊盘和走线")
        if name == "layout":
            cmd.add_argument("--fixed", nargs="+", default=[], help="固定的器件位号")
        cmd.add_argument("--out", type=Path, help="全新目录，默认 runs 下唯一目录")
    return p


def main(argv=None):
    args = parser().parse_args(argv)
    dest = None
    summary = {"command": args.command, "warnings": []}
    try:
        if args.command == "setup":
            summary["tools"] = check_tools(install=True, extras=args.extras)
        elif args.command == "doctor":
            summary["environment"] = doctor()
        elif args.command == "catalog":
            if not all(CODE.fullmatch(c) for c in args.codes):
                raise ValueError("请输入 C 开头的商品编号")
            doctor()
            summary["library"] = catalog(sorted(set(args.codes)))
        else:
            target = (args.out or ROOT / "runs").resolve()
            if args.command == "verify":
                source = args.source.resolve()
                if target.is_relative_to(source.parent if source.is_file() else source):
                    raise ValueError("输出目录不能在被校验的工程内")
            if args.out:
                target.mkdir(parents=True, exist_ok=False)
                dest = target
            else:
                target.mkdir(exist_ok=True)
                dest = Path(tempfile.mkdtemp(prefix=args.command + "-", dir=target))
            summary["out"] = str(dest)
            if args.command == "intake":
                data = intake(args.source, dest)
                dump(dest / "intake.json", data)
                summary.update(
                    stage="reference-only", parts=len(data["parts"]), warnings=data["unresolved"]
                )
            else:
                circuit(args, dest, summary)
        summary["ok"] = True
    except Exception as exc:  # noqa: BLE001 - CLI errors must also reach the JSON run report.
        summary.update(ok=False, error=f"{type(exc).__name__}: {exc}")
    if dest:
        try:
            dump(dest / "summary.json", summary)
        except OSError as exc:
            # 磁盘写入失败时，仍通过标准输出交付原始错误和报告路径。
            cause = summary.get("error")
            message = f"summary.json 写入失败 {exc}"
            summary.update(ok=False, error=f"{cause} / {message}" if cause else message)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
