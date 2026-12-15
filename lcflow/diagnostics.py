"""Read-only evidence for named wire endpoints and physical pads, never a replacement ERC."""

import json
from collections import Counter, defaultdict
from math import isfinite
from pathlib import Path

from .checks import reject_constant, unique


def read_docs(path: Path):
    """Replay updates and empty-body deletions within each DOCHEAD, in file order."""
    docs = {}
    current = None
    with path.open(encoding="utf-8-sig") as rows:
        for line_no, line in enumerate(rows, 1):
            if not line.strip():
                continue
            try:
                head, raw = line.rstrip().split("||", 1)
                raw = raw.removesuffix("|")
                header = json.loads(head, object_pairs_hook=unique, parse_constant=reject_constant)
                body = json.loads(raw, object_pairs_hook=unique, parse_constant=reject_constant) if raw else None
                kind = header["type"]
                if not isinstance(kind, str) or not kind or (raw and not isinstance(body, dict)):
                    raise ValueError("记录类型或记录体无效")
                if kind == "DOCHEAD":
                    uuid, doc_type = body["uuid"], body["docType"]
                    if not all(isinstance(v, str) and v for v in (uuid, doc_type)):
                        raise ValueError("DOCHEAD 缺少有效 uuid/docType")
                    current = docs.setdefault(uuid, {"uuid": uuid, "docType": doc_type, "entries": {}})
                    if current["docType"] != doc_type:
                        raise ValueError(f"DOCHEAD {uuid} 类型冲突")
                    continue
                if current is None:
                    raise ValueError("记录出现在 DOCHEAD 之前")
                rid = header["id"]
                if not isinstance(rid, str) or not rid:
                    raise ValueError("记录 id 无效")
                key = kind, rid
                if body is None:
                    current["entries"].pop(key, None)
                else:
                    current["entries"][key] = body
            except (ValueError, KeyError, TypeError) as exc:
                raise ValueError(f"{path}:{line_no} 记录无效 {exc}") from exc
    if not docs:
        raise ValueError(f"{path} 缺少 DOCHEAD")
    return docs


def _document(project, extension, kind):
    files = list(project.rglob("*." + extension))
    if len(files) != 1:
        raise ValueError(f"需要唯一 .{extension} 文件，实际 {len(files)}")
    docs = read_docs(files[0])
    main = [d for d in docs.values() if d["docType"] == kind]
    if len(main) != 1:
        raise ValueError(f"需要唯一 {kind} 文档，实际 {len(main)}")
    return docs, main[0]


def _records(doc, kind):
    return {rid: body for (t, rid), body in doc["entries"].items() if t == kind}


def _attrs(doc):
    attrs = defaultdict(dict)
    for a in _records(doc, "ATTR").values():
        parent, key = a.get("parentId"), a["key"]
        if key in attrs[parent] and attrs[parent][key] != a.get("value"):
            raise ValueError(f"{parent} 属性 {key} 有多个不同值")
        attrs[parent][key] = a.get("value")
    return attrs


def _number(v):
    if type(v) not in (int, float) or not isfinite(v):
        raise ValueError(f"无效数值 {v!r}")
    return v


def _turns(angle):
    if _number(angle) % 90:
        raise ValueError(f"不支持非正交旋转 {angle}")
    return int(angle // 90) % 4


def _pin_tip(comp, pin):
    # Confirmed against getAllPinsByPrimitiveId at all four orientations.
    if pin.get("yAxisDirection") != "up":
        raise ValueError("引脚需要明确向上的 Y 轴")
    x, y = _number(pin["x"]), _number(pin["y"])
    dx, dy = ((x, y), (-y, x), (-x, -y), (y, -x))[_turns(comp.get("rotation", 0))]
    mirror = comp.get("isMirror", False)
    if not isinstance(mirror, bool):
        raise ValueError("非法 isMirror")
    return round(_number(comp["x"]) + (-dx if mirror else dx), 9), round(_number(comp["y"]) + dy, 9)


def _wire_nodes(sheet, attrs, errors):
    nodes = defaultdict(set)
    segments = []
    wires = _records(sheet, "WIRE")
    seen = set()
    if any(a.get("_NETLABEL_") for a in attrs.values()):
        errors.append("不支持独立 _NETLABEL_，需要显式命名 WIRE")
    for lid, line in _records(sheet, "LINE").items():
        wid = line.get("lineGroup")
        if not wid:
            continue  # graphic
        if line.get("yAxisDirection") != "up":
            raise ValueError(f"SCH LINE {lid} 需要明确向上的 Y 轴")
        net = attrs[wid].get("NET")
        if wid not in wires or not isinstance(net, str) or not net.strip() or net == "NC":
            errors.append(f"SCH LINE {lid} 缺少有效 WIRE 或 NET")
            continue
        seen.add(wid)
        a, b = [(round(_number(line[k + "X"]), 9), round(_number(line[k + "Y"]), 9)) for k in ("start", "end")]
        if a == b:
            errors.append(f"SCH LINE {lid} 零长度线段")
            continue
        nodes[a].add(net)
        nodes[b].add(net)
        segments.append((a, b, net))
    for wid in wires.keys() - seen:
        errors.append(f"SCH WIRE {wid} 缺少有效 LINE")
    for pt, nets in nodes.items():
        if len(nets) > 1:
            errors.append(f"SCH {pt} 异名网络冲突 {sorted(nets)}")
    return nodes, segments


def _on_interior(point, start, end):
    """A tip on an unsplit wire is ambiguous, even if marked NC."""
    x, y = point
    x1, y1 = start
    x2, y2 = end
    return (
        (min(x1, x2) < x < max(x1, x2) or min(y1, y2) < y < max(y1, y2))
        and (x - x1) * (y2 - y1) == (y - y1) * (x2 - x1)
    )


def _resolve_aliases(declared, observed, design_nets, errors):
    """Only actual, declared symbols can bridge the two local schematic names."""
    if not isinstance(declared, list):
        raise ValueError("aliases 必须是列表")
    pairs = Counter()
    for pair in declared:
        if (not isinstance(pair, list) or len(pair) != 2
                or not all(isinstance(n, str) and n.strip() and n == n.strip() for n in pair)):
            raise ValueError(f"无效 aliases 网名对 {pair!r}")
        if "NC" in pair or pair[0] == pair[1]:
            errors.append(f"aliases 不得涉及 NC 或同网自短接 {pair}")
            continue
        pairs[tuple(sorted(pair))] += 1
    actual = Counter(tuple(sorted(pair)) for pair in observed)
    for pair, count in (pairs - actual).items():
        errors.append(f"短接声明未实证 {pair} 缺 {count} 处")
    for pair, count in (actual - pairs).items():
        errors.append(f"未声明的短接符 {pair} 多 {count} 处")

    parent = {}

    def find(name):
        parent.setdefault(name, name)
        while parent[name] != name:
            parent[name] = parent[parent[name]]
            name = parent[name]
        return name

    for a, b in pairs & actual:
        parent[find(a)] = find(b)
    groups = defaultdict(set)
    for name in parent:
        groups[find(name)].add(name)
    mapping = {}
    for members in groups.values():
        targets = members & design_nets
        if len(targets) != 1:
            errors.append(f"短接符 {sorted(members)} 必须对应唯一设计网络，实际 {sorted(targets)}")
        else:
            mapping.update(dict.fromkeys(members, next(iter(targets))))
    return mapping


def _schematic(project, design, expected, errors):
    docs, sheet = _document(project, "esch2", "SCH_PAGE")
    attrs = _attrs(sheet)
    nodes, segments = _wire_nodes(sheet, attrs, errors)
    pins, shorts, mirrors, pairs = {}, [], [], []
    seen = set()
    for cid, comp in _records(sheet, "COMPONENT").items():
        props = attrs[cid]
        ref = props.get("Designator")
        sym = docs.get(props.get("Symbol"))
        if not sym or sym["docType"] != "SYMBOL":
            errors.append(f"SCH {ref or cid} 缺少 Symbol")
            continue
        metadata = _records(sym, "META")
        if len(metadata) != 1:
            raise ValueError(f"SCH {ref or cid} 符号需要唯一 META")
        kind = next(iter(metadata.values()))["docType"]  # EDMT_EditorDocumentType
        symbol_pins = _records(sym, "PIN")
        if kind in (20, 21) and not symbol_pins:
            continue
        if comp.get("yAxisDirection") != "up":
            raise ValueError(f"SCH {cid} 需要明确向上的 Y 轴")
        points = {pid: _pin_tip(comp, b) for pid, b in symbol_pins.items()}
        for pt in points.values():
            for a, b, net in segments:
                if _on_interior(pt, a, b):
                    errors.append(f"SCH {ref or cid} 引脚 {pt} 落在 {net} 线段中间，需拆点或移线复核")
        nc = {pid for pid in points if attrs[f"{cid}-{pid}"].get("NO_CONNECT") == "yes"}
        if kind == 18:
            name = props.get("Global Net Name")
            ends = points.values() if points else [(_number(comp["x"]), _number(comp["y"]))]
            if not name or any(nodes[p] != {name} for p in ends):
                errors.append(f"SCH 电源标识 {cid} 与导线网络 {name!r} 不符")
            continue
        if kind == 22:
            ends = sorted(points.values())
            nets = [next(iter(nodes[p])) if len(nodes[p]) == 1 else None for p in ends]
            shorts.append(dict(id=cid, at=[comp["x"], comp["y"]], ends=list(map(list, ends)), nets=nets))
            if nc or len(ends) != 2 or len(set(ends)) != 2 or None in nets or nets[0] == nets[1]:
                errors.append(f"SCH 短接符 {cid} 需要两个独立且已接线的端点 {ends} {nets}")
            else:
                pairs.append(nets)
            continue
        if kind != 2 or len(_records(sym, "PART")) > 1:
            errors.append(f"SCH {ref or cid} 不支持多单元或符号类型 {kind}")
            continue
        if not ref or ref in seen or not points:
            errors.append(f"SCH {cid} 缺少或重复位号、无引脚 {ref!r}")
            continue
        seen.add(ref)
        if comp.get("isMirror"):
            mirrors.append(ref)
        pin_attrs = _attrs(sym)
        for pid, pt in points.items():
            num = pin_attrs[pid].get("Pin Number")
            if not isinstance(num, str) or not num or (ref, num) in pins:
                errors.append(f"SCH {ref} 缺少脚号或重复脚号 {num!r}")
                continue
            nets = nodes[pt]
            if len(nets) != (0 if pid in nc else 1):
                errors.append(f"SCH {ref}.{num} 在 {pt} 的 NO_CONNECT 或接线不符 {sorted(nets)}")
            pins[ref, num] = dict(at=list(pt), rawNet=next(iter(nets)) if len(nets) == 1 else None, nc=pid in nc)

    mapping = _resolve_aliases(design.get("aliases", []), pairs, set(expected.values()) - {"NC"}, errors)
    for key, pin in pins.items():
        raw = pin["rawNet"]
        if ("NC" if pin["nc"] else mapping.get(raw, raw)) != expected.get(key):
            errors.append(f"SCH {key[0]}.{key[1]} 原始网 {raw!r} 与设计 {expected.get(key)!r} 不符")
    return pins, mirrors, shorts


def _inspect_slot(ref, num, pid, pad, min_drill, errors):
    label = f"PCB {ref}.{num} ({pid})"
    hole, copper = pad["hole"], pad["defaultPad"]
    angle = pad.get("relativeAngle", 0)
    x, y = (_number(pad.get("padOffset" + axis, 0)) for axis in "XY")
    hw, hh = _number(hole["width"]), _number(hole["height"])
    info = dict(ref=ref, pin=num, padId=pid, padType=copper.get("padType"), relativeAngle=angle,
                padOffsetX=x, padOffsetY=y, slotMil=[hw, hh], axisMarginsMil=None)
    if min(hw, hh) < min_drill:
        errors.append(f"{label} 槽径 {min(hw, hh)} mil 低于 minDrill {min_drill} mil")
    if pad.get("specialPad") or info["padType"] not in ("OVAL", "RECT") or _number(angle) % 90:
        errors.append(f"{label} 不支持特殊焊盘或非正交槽孔 relativeAngle={angle}")
        return info
    if _turns(angle) % 2:
        hw, hh = hh, hw
    mx = (_number(copper["width"]) - hw) / 2 - abs(x)
    my = (_number(copper["height"]) - hh) / 2 - abs(y)
    info["axisMarginsMil"] = [round(mx, 4), round(my, 4)]
    if min(mx, my) < 0:
        errors.append(f"{label} 槽孔轴向铜皮余量为负 {info['axisMarginsMil']}")
    return info


def _pcb(project, min_drill, expected, errors):
    docs, board = _document(project, "epcb2", "PCB")
    attrs = _attrs(board)
    nets = {}
    for rid, row in _records(board, "PAD_NET").items():
        tag, cid, num, pid = json.loads(rid)
        if tag != "PAD_NET" or not all(isinstance(v, str) and v for v in (cid, num, pid)):
            raise ValueError(f"无效 PAD_NET {rid}")
        if (cid, pid) in nets:
            errors.append(f"重复 PAD_NET {rid}")
        nets[cid, pid] = num, row["padNet"]

    count, slots, pads, seen = 0, [], defaultdict(list), set()
    for cid, comp in _records(board, "COMPONENT").items():
        ref = attrs[cid].get("Designator")
        if not ref or ref in seen or comp.get("layerId") != 1 or comp.get("isMirror"):
            errors.append(f"PCB {cid} 缺少或重复位号、非顶层封装 {ref!r}")
            continue
        seen.add(ref)
        _number(comp.get("angle", 0))  # Slot margins use the pad's local axes.
        fp = docs.get(attrs[cid].get("Footprint"))
        fp_pads = _records(fp, "PAD") if fp and fp["docType"] == "FOOTPRINT" else {}
        if not fp_pads:
            errors.append(f"PCB {ref} 缺少 Footprint 或焊盘")
            continue
        for pid, pad in fp_pads.items():
            count += 1
            num = pad["num"]
            if not isinstance(num, str) or not num.strip():
                raise ValueError(f"PCB {ref} ({pid}) 无效焊盘号")
            number, net = nets.pop((cid, pid), (None, None))
            if number != num:
                errors.append(f"PCB {ref}.{num} ({pid}) 缺少 PAD_NET 或脚号不一致 {number!r}")
            want = expected.get((ref, num))
            if net != ("" if want == "NC" else want):
                errors.append(f"PCB {ref}.{num} ({pid}) 物理焊盘网络 {net!r} 与设计 {want!r} 不符")
            pads[ref, num].append(net)
            hole = pad.get("hole") or {}
            if hole.get("holeType") == "SLOT":
                slots.append(_inspect_slot(ref, num, pid, pad, min_drill, errors))
            elif hole.get("holeType") not in (None, "ROUND"):
                errors.append(f"PCB {ref}.{num} ({pid}) 不支持的孔型")
    for cid, pid in nets:
        errors.append(f"PAD_NET 指向不存在的器件或焊盘 {cid} {pid}")
    return pads, count, slots


def diagnose(project: Path, design: dict) -> dict:
    """The CLI validates design and compares both desktop netlists separately."""
    refs = [p["id"].upper() for p in design["parts"]]
    if not refs or len(set(refs)) != len(refs) or design.get("pcb") is False:
        raise ValueError("诊断需要 PCB 和非空、位号唯一的器件表")
    expected = {(p["id"], n): net for p in design["parts"] for n, net in p["pins"].items()}
    min_drill = _number(design.get("pcb", {}).get("rules", {}).get("minDrill", 12))
    if min_drill <= 0:
        raise ValueError("minDrill 必须大于 0")
    errors = []
    pins, mirrors, shorts = _schematic(project, design, expected, errors)
    pads, count, slots = _pcb(project, min_drill, expected, errors)
    for side, actual in (("SCH", pins), ("PCB", pads)):
        for ref, num in sorted(expected.keys() ^ actual.keys()):
            errors.append(f"{side} {ref}.{num} 缺少或多余引脚")
    rows = [
        dict(ref=ref, pin=num, designNet=net, padNets=pads.get((ref, num), []), **pins.get((ref, num), {}))
        for (ref, num), net in expected.items()
    ]
    return dict(errors=errors, mirrors=mirrors, shorts=shorts, pins=rows, pads=count, slots=slots)
