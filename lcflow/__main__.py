"""Run from the repository root with uv run --frozen python -m lcflow."""

import argparse
import base64
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

from . import checks
from .bom import CODE, compare_bom, intake, read_bom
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


def verify(design, dest, summary, fixed=None):
    project = dest / "project"
    pcb = design["pcb"] is not False
    args = ["--dir", project, "--design", dest / "design.json", "--json"]
    export = invoke(index_of(project), pcb=pcb, images=True)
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
        summary["spacing"] = {
            "clientPreset": spacing.get("preset"),
            "localClearanceMil": design["pcb"].get("rules", {}).get("clearance", 10),
        }
        if not spacing.get("rules"):
            summary["warnings"].append("未取得客户端间距矩阵，需在立创中核对实际规则。")
        rats = export["pcb"]["ratlines"]
        summary["ratlines"] = rats.get("total", len(rats["items"]) if not rats["hasMore"] else None)
    if issues:
        raise ValueError(" / ".join(issues[:6]))
    erc = json.loads(skill("erc.js", *args, *([] if pcb else ["--no-pcb"]), log=dest / "erc.json"))
    if erc["errors"] != []:
        raise ValueError("ERC 失败")
    summary["warnings"].extend(erc["warnings"])
    if fixed is not None:
        drc = json.loads(skill("drc.js", *args, "--placed-only", log=dest / "placement-drc.json"))
        checks.check_placement(drc)
        summary["skipped"] = drc["skipped"]
        summary["warnings"].extend(drc["findings"])
        summary["warnings"].append("仅供布线前评估。未验收 PCB 连通性，完整 DRC 见 client.json。")
        summary["stage"] = "placement-candidate"
        dump(
            dest / "place.json",
            {p["ref"]: [p["x"], p["y"], round(p["angle"], 6) % 360] for p in export["placements"]},
        )
    elif pcb:
        options = ["--pour-net", design["bottomPlane"]["net"]] if "bottomPlane" in design else []
        drc = json.loads(skill("drc.js", *args, "--routed", *options, log=dest / "drc.json"))
        if (
            drc["mode"] != "routed"
            or drc["errors"] != 0
            or drc["skipped"]
            or not drc["counts"]["tracks"]
        ):
            raise ValueError("本地 routed DRC 不完整或失败")
        summary["copper"] = drc["counts"]
        summary["warnings"].extend(drc["findings"])
    summary["project"] = str(index_of(project))
    summary["sha256"] = snapshot(project)
    if fixed is None:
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
    checks.validate(design, geometry=geometry or layout, verify=args.command == "verify")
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
        verify(design, dest, summary)
        return

    library = catalog(sorted({p["lcsc"] for p in design["parts"]}))
    dump(dest / "library.json", library)
    checks.match_library(design, library)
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
    checks.check_build(report, not layout and design["pcb"] is not False)
    summary["warnings"].extend(report["validate"]["warnings"] + report["lint"]["findings"])
    if layout:
        status = invoke(index_of(project), pcb=True, fixed=args.fixed)
        dump(dest / "layout-job.json", status)
        if status.get("state") != "completed" or status.get("partial"):
            raise ValueError("自动布局未完整结束")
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
        ("intake", "读取中文 BOM 或题目目录"),
        ("geometry", "查询真实符号引脚和焊盘坐标"),
        ("plan", "预检几何与网络，不生成工程"),
        ("layout", "从全新无铜副本获取官方自动布局候选"),
        ("build", "生成全新工程并重开验收"),
        ("verify", "复制已有工程，与设计逐脚比较并复查 DRC"),
    ]:
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("source" if name == "intake" else "design", type=Path)
        if name != "intake":
            cmd.add_argument("--bom", type=Path, help="参考 .xlsx 或 intake.json，按位号与商品编号核对")
            cmd.add_argument("--subset", action="store_true", help="允许只取 BOM 中的一部分")
        if name == "verify":
            cmd.add_argument("source", type=Path)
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
            if args.out:
                target = args.out.resolve()
                if args.command == "verify":
                    source = args.source.resolve()
                    if target.is_relative_to(source.parent if source.is_file() else source):
                        raise ValueError("输出目录不能在被校验的工程内")
                target.mkdir(parents=True, exist_ok=False)
                dest = target
            else:
                runs = ROOT / "runs"
                runs.mkdir(exist_ok=True)
                dest = Path(tempfile.mkdtemp(prefix=args.command + "-", dir=runs))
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
        dump(dest / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["ok"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
