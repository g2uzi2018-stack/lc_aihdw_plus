"""Validate input before writing, then compare BOTH independent desktop exports."""

import json
import re
from collections import Counter
from math import isclose, isfinite

from .bom import CODE, REF


def unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"重复 JSON 键 {key}")
        obj[key] = value
    return obj


def reject_constant(token):
    raise ValueError(f"JSON 不允许非有限数值 {token}")


def read_json(path):
    return json.loads(
        path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=reject_constant
    )


def is_placement(design):
    return design["pcb"] is not False and design["pcb"].get("mode") == "placed-only"


def validate(design, *, geometry=False, verify=False):
    names = [design["name"], *design.get("sheetNames", [])]
    names += [design[k] for k in ("sheetName", "schematic", "pcbName") if k in design]
    sheet = design.get("sheet", {})
    names += [sheet[k] for k in ("name", "title", "schematic") if k in sheet]
    names += [b["name"] for b in design.get("blocks", []) if "name" in b]
    for name in names:
        if not re.fullmatch(r"[\w .()+-]{1,90}", name) or name.strip(" .") != name:
            raise ValueError(f"工程或图页名称无效 {name!r}")
    seen = set()
    for part in design["parts"]:
        ref = part["id"]
        if not REF.fullmatch(ref) or ref.upper() in seen:
            raise ValueError(f"无效或重复位号 {ref}")
        seen.add(ref.upper())
        if not CODE.fullmatch(part["lcsc"]) or not part["ic"] or not part["package"]:
            raise ValueError(f"{ref} 需声明精确的 lcsc、ic 和 package，请先用 catalog 查询")
        if "symbol" in part or "footprint" in part:
            raise ValueError(f"{ref} 请使用系统库 ic，不能混入本地符号或封装")
        pins = part["pins"]
        if (
            not isinstance(pins, dict)
            or not pins
            or any(
                not key.strip() or not isinstance(net, str) or not net.strip() or net != net.strip()
                for key, net in pins.items()
            )
        ):
            raise ValueError(f"{ref} 需要完整引脚号 → 网络，未用脚写 NC")
    if not seen:
        raise ValueError("空器件表")
    expect = design.get("expect", {})
    if not isinstance(expect, dict) or expect.keys() - {"decoupling", "pairs", "valueRange", "divider"}:
        raise ValueError("expect 包含当前官方版本不支持的规则，请核对字段名")
    if "decoupling" in expect and type(expect["decoupling"]) is not bool:
        raise ValueError("expect.decoupling 必须是布尔值")
    if expect.get("decoupling"):
        # The official check iterates declared supplies. With no rails it passes vacuously.
        powers = dict(design.get("powers", {}))
        for name, spec in design.get("nets", {}).items():
            if isinstance(spec, dict) and spec.get("power"):
                powers[name] = spec["power"]
        nets = {net for p in design["parts"] for net in p["pins"].values()} - {"NC"}
        if set(powers.values()) != {"up", "down"} or not powers.keys() <= nets:
            raise ValueError("去耦检查需要 powers 声明实际使用的电源 up 和地 down")
    if geometry:
        return
    if not verify and not design.get("sch", {}).get("wires"):
        raise ValueError("缺少原理图导线")
    if design["pcb"] is False:
        if "bottomPlane" in design or "silk" in design:
            raise ValueError("仅原理图不能声明铺铜或丝印")
        return
    pcb = design["pcb"]
    if verify and is_placement(design):
        if design.get("board", {}).get("layers", 2) != 2:
            raise ValueError("placed-only 复核需要双层 PCB")
        if "bottomPlane" in design or any(pcb.get(k) for k in ("tracks", "vias", "pour")):
            raise ValueError("placed-only 复核不能声明走线、过孔或铺铜")
    elif pcb.get("mode", "routed") != "routed" or (not verify and not pcb.get("tracks")):
        raise ValueError("完整构建需要 routed 和显式走线，布局草稿请用 geometry")
    if set(pcb.get("place", {})) != {p["id"] for p in design["parts"]}:
        raise ValueError("PCB 布局位号不完整或多余")
    for ref, pos in design.get("silk", {}).items():
        if (
            ref not in pcb["place"] or not isinstance(pos, list) or len(pos) not in (2, 3)
            or not all(type(v) in (int, float) and isfinite(v) for v in pos)
            or (len(pos) == 3 and pos[2] not in (0, 90, 180, 270))
        ):
            raise ValueError(f"无效丝印声明 {ref}")
    if "bottomPlane" in design:
        plane = design["bottomPlane"]
        board = design.get("board")
        if (
            not isinstance(board, dict) or not {"width", "height"} <= board.keys()
            or not 0 < 2 * plane["inset"] < min(board["width"], board["height"])
            or board.get("layers", 2) != 2
            or plane["net"] == "NC"
            or not any(plane["net"] in p["pins"].values() for p in design["parts"])
        ):
            raise ValueError("底层铺铜需要双层矩形板、有效内缩和已有网络")


def match_library(design, library):
    for p in design["parts"]:
        item = library[p["lcsc"]]
        for field in ("ic", "package"):
            if p[field] != item[field]:
                raise ValueError(f"{p['id']} {field} 声明 {p[field]}，系统库为 {item[field]}")
        diff = set(p["pins"]) ^ set(item["pins"])
        if diff:
            raise ValueError(f"{p['id']} 系统库与设计的脚号差异 {sorted(diff)}")


def check_build(report, pcb):
    for check in ("validate", "erc"):
        if report[check]["errors"] != []:
            raise ValueError(f"{check} 失败，查看 build.json")
    if report["audit"]["ok"] is not True or report["lint"]["errors"] != 0:
        raise ValueError("设计网表审计或图面检查未通过")
    if pcb and (
        report["netcheck"]["match"] is not True
        or report["pcb"]["rats"] != 0
        or report["drc"]["mode"] != "routed"
        or report["drc"]["errors"] != 0
    ):
        raise ValueError("网表或布线检查未通过，查看 build.json")


def check_placement(report):
    if (
        report["errors"] != 0
        or report["mode"] != "placed-only"
        or set(report["skipped"]) != {"D004", "D006"}
        or any(report["counts"][k] != 0 for k in ("tracks", "vias", "pours"))
    ):
        raise ValueError("布局检查不完整、异常或含残留走线、过孔、铺铜")


def compare(design, export, *, fixed=None):
    # Only automatic layout may change unfixed positions. Verify compares every part.
    issues = []
    expected = {p["id"]: p for p in design["parts"]}
    board = design["pcb"] is not False
    placement = is_placement(design)
    bom = []
    for kind in ("sch", "pcb") if board else ("sch",):
        data = export[kind]
        if (kind == "sch" or not placement) and (data["passed"] is not True or data["errors"] != []):
            issues.append(f"{kind} 客户端严格 DRC 未通过，请检查 client.json")
        seen = set()
        for obj in data["raw"]["components"].values():
            props = obj["props"]
            ref = props["Designator"]
            if ref not in expected or ref in seen:
                issues.append(f"{kind} 多余或重复位号 {ref}")
                continue
            seen.add(ref)
            part = expected[ref]
            if kind == "sch":
                bom.append(
                    {
                        "id": ref,
                        "lcsc": props.get("Supplier Part"),
                        "ic": props.get("DeviceName"),
                        "package": props.get("FootprintName"),
                        "value": props.get("Value"),
                        "manufacturer": props.get("Manufacturer"),
                        "mpn": props.get("Manufacturer Part"),
                    }
                )
            for key, attr in (
                ("lcsc", "Supplier Part"),
                ("package", "FootprintName"),
                ("ic", "DeviceName"),
                ("value", "Value"),
            ):
                if key in part and props.get(attr) != part[key]:
                    issues.append(f"{kind} {ref} {key}={props.get(attr)!r}，应为 {part[key]!r}")
            pins = obj["pinInfoMap"]
            for num in sorted(set(pins) | set(part["pins"])):
                net = part["pins"].get(num)
                actual = pins.get(num, {}).get("net")
                if net is None or actual != ("" if net == "NC" else net):
                    issues.append(f"{kind} {ref}.{num} 实际 {actual!r}，设计 {net!r}")
        if missing := expected.keys() - seen:
            issues.append(f"{kind} 缺少器件 {sorted(missing)}")
    if board:
        drc = export["pcb"]["drc"]
        if (
            type(drc.get("failedItems")) is not int or drc["failedItems"] != 0
            or type(drc.get("totalCount")) is not int or drc["totalCount"] < 0
            or not isinstance(drc.get("violations"), list) or drc.get("state") not in ("passed", "failed")
        ):
            issues.append("PCB 客户端 DRC 未完整执行")
        elif placement:
            if (
                drc["totalCount"] != len(drc["violations"])
                or any(v.get("errorType") != "No Connection" for v in drc["violations"])
                or (not drc["violations"] and export["pcb"]["passed"] is not True)
            ):
                issues.append("布局候选存在未连接以外的违规或 DRC 明细不完整")
        elif drc["state"] != "passed" or drc["totalCount"] or drc["violations"]:
            issues.append("PCB 客户端仍有 DRC 违规")
        if placement and export["pours"] != []:
            issues.append("布局候选中存在额外铺铜")
        rats = export["pcb"]["ratlines"]
        if not placement and (
            rats["items"] != [] or rats["hasMore"] is not False or rats.get("total", 0) != 0
        ):
            issues.append("PCB 存在未接飞线")
        placements = export["placements"]
        if sorted(p["ref"] for p in placements) != sorted(expected):
            issues.append("PCB 位号与设计不符")
        for p in placements:
            ref = p["ref"]
            if ref not in expected:
                continue
            if fixed is not None:
                if p["layer"] != 1:
                    issues.append(f"{ref} 不在顶层，声明式构建无法复用")
                if ref not in fixed:
                    continue
                if p["locked"] is not True:
                    issues.append(f"{ref} 锁定状态丢失")
            x, y, *angle = design["pcb"]["place"][ref]
            delta = (p["angle"] - (angle or [0])[0] + 180) % 360 - 180
            if (
                p["layer"] != 1
                or not isclose(p["x"], x, abs_tol=0.01, rel_tol=0)
                or not isclose(p["y"], y, abs_tol=0.01, rel_tol=0)
                or not isfinite(delta)
                or abs(delta) > 0.01
            ):
                issues.append(f"PCB {ref} 位姿或板面不符")
        if "bottomPlane" in design and not any(
            p["net"] == design["bottomPlane"]["net"] and p["layer"] == 2 and p["regions"] > 0
            for p in export["pours"]
        ):
            issues.append("底层未回读到声明网络的有效覆铜")
        for ref, (x, y, *angle) in design.get("silk", {}).items():
            if not any(
                a["ref"] == ref
                and a["visible"] is True
                and abs((a["angle"] - (angle or [0])[0] + 180) % 360 - 180) < 0.01
                and abs(a["x"] - x) <= 0.01
                and abs(a["y"] - y) <= 0.01
                for a in export["silk"]
            ):
                issues.append(f"{ref} 丝印回读不符")
    return issues, bom


def compare_routing(pcb, actual, *, design_nets=None):
    """Compare saved primitives as multisets. Preserve breaks, widths and drill sizes."""
    def mil(v):
        if type(v) not in (int, float) or not isfinite(v):
            raise ValueError(f"无效尺寸或坐标 {v!r}")
        return round(v, 6)

    def point(pair):
        x, y = pair
        return mil(x), mil(y)

    def primitives(kind, items):
        if not isinstance(items, list):
            raise ValueError(f"{kind} 应为数组")
        for i, item in enumerate(items):
            net = item.get("net") if isinstance(item, dict) else None
            if not net or (design_nets is not None and net not in design_nets):
                raise ValueError(f"{kind}[{i}] 网络 {net!r} 未连接设计引脚，无法复用")
            if kind == "vias":
                diameter, drill = mil(item["diameter"]), mil(item["drill"])
                if not 0 < drill < diameter:
                    raise ValueError(f"vias[{i}] 孔径或外径无效")
                yield net, point(item["at"]), diameter, drill
            else:
                pts = [point(p) for p in item["points"]]
                layer, width = item["layer"], mil(item["width"])
                if type(layer) not in (int, float) or layer not in (1, 2) or width <= 0 or len(pts) < 2:
                    raise ValueError(f"tracks[{i}] 铜层、线宽或端点无效")
                for a, b in zip(pts, pts[1:]):
                    if a == b:
                        raise ValueError(f"tracks[{i}] 零长度走线")
                    yield net, layer, width, min(a, b), max(a, b)

    issues = []
    if actual.get("copperLayers") != 2:
        issues.append(f"走线提取需要双层 PCB，客户端铜层数为 {actual.get('copperLayers')}")
    if actual["arcs"] or actual["specialVias"] or actual.get("inner"):
        issues.append("走线提取只支持双层板直线和普通通孔，检测到内层布线、铜层圆弧或特殊过孔")
    if pcb.get("mode") == "placed-only":
        if actual["tracks"] != [] or actual["vias"] != []:
            issues.append("布局候选中存在走线或过孔")
        return issues
    if not actual["tracks"]:
        issues.append("客户端未回读到有效直线走线")
    for kind in ("tracks", "vias"):
        try:
            got = Counter(primitives(kind, actual[kind]))
            if kind not in pcb:
                continue
            want = Counter(primitives(kind, pcb[kind]))
        except (ValueError, KeyError, TypeError) as exc:
            issues.append(f"{kind} 未完成走线比对 {exc}")
            continue
        for label, diff in (("缺少", want - got), ("多出", got - want)):
            if diff:
                issues.append(f"{kind} {label} {diff.total()}，首项 {next(iter(diff))}")
    return issues
