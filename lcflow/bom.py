"""Read-only import for the Chinese BOM template and its reference PDFs."""

import hashlib
import re
from pathlib import Path

REF = re.compile(r"[A-Za-z][A-Za-z0-9_]*\d+")
CODE = re.compile(r"C[0-9]+")


def parse_rows(rows):
    columns = None
    parts, warnings = {}, []
    required = {"位号", "数量", "封装", "值", "商品编号"}
    for rownum, raw in enumerate(rows, 1):
        cells = ["" if c is None else str(c).strip() for c in raw]
        if columns is None:
            if required.issubset(cells):
                columns = {name: cells.index(name) for name in required}
            continue
        if set(cells) <= {"", "\\"}:
            continue
        fields = {key: cells[i] for key, i in columns.items()}
        ref = fields["位号"]
        # U4（U4.1,U4.2,U4.3,U4.4） is one physical component.
        units = re.fullmatch(r"(\w+\d+)[（(]([^()（）]+)[）)]", ref)
        if units:
            unit_names = re.split(r"[,，]\s*", units[2])
            if not all(re.fullmatch(re.escape(units[1]) + r"\.\d+", u) for u in unit_names):
                raise ValueError(f"第 {rownum} 行多单元位号不一致 {ref}")
            ref = units[1]
        refs = [s.strip() for s in re.split(r"[,，、;；]", ref)]
        if not fields["数量"].isdigit() or len(refs) != int(fields["数量"]):
            raise ValueError(f"第 {rownum} 行数量与位号不符 {fields}")
        code = fields["商品编号"].upper()
        if not CODE.fullmatch(code):
            warnings.append({"row": rownum, "refs": refs, "unresolved": code})
            code = None
        for key in refs:
            if not REF.fullmatch(key) or key.upper() in parts:
                raise ValueError(f"第 {rownum} 行位号无效或重复 {key}")
            parts[key.upper()] = {
                "id": key,
                "lcsc": code,
                "value": fields["值"],
                "package": fields["封装"],
                "row": rownum,
                "sourceRef": fields["位号"],
            }
    if not parts:
        raise ValueError("未找到非空 BOM，表头需要 位号 / 数量 / 封装 / 值 / 商品编号")
    return {"parts": list(parts.values()), "unresolved": warnings}


def read_bom(file):
    import openpyxl

    book = openpyxl.load_workbook(file, read_only=True, data_only=False)
    try:
        if len(book.worksheets) != 1:
            raise ValueError("仅支持单工作表 BOM，请导出所需表")
        sheet = book.worksheets[0]
        return {
            **parse_rows(sheet.values),
            "sheet": sheet.title,
            "source": file.name,
            "sha256": hashlib.sha256(file.read_bytes()).hexdigest(),
        }
    finally:
        book.close()


def compare_bom(design, data, subset=False):
    """Match physical identities. A renamed designator must have an explicit source."""
    rows = {row["id"]: row for row in data["parts"]}
    if len(rows) != len(data["parts"]):
        raise ValueError("参考 BOM 含重复位号")
    used, notes = {}, []
    for part in design["parts"]:
        ref = part.get("bomRef", part["id"])
        if ref not in rows or ref in used:
            raise ValueError(f"参考 BOM 位号不存在或重复映射 {ref}")
        source = rows[ref]
        if not source["lcsc"] or part["lcsc"] != source["lcsc"]:
            raise ValueError(f"{ref} 商品编号不同，BOM {source['lcsc']}，设计 {part['lcsc']}")
        if part.get("value") is not None and part["value"] != source["value"]:
            raise ValueError(f"{ref} 标称值不同，BOM {source['value']}，设计 {part['value']}")
        if part["package"] != source["package"]:
            notes.append(f"{ref} 复核封装别名 {source['package']} / {part['package']}")
        used[ref] = part["id"]
    remaining = sorted(rows.keys() - used.keys())
    if remaining and not subset:
        raise ValueError(f"设计缺少 {len(remaining)} 个 BOM 位号，含 {remaining[:6]}")
    return {
        "sourceSha256": data["sha256"],
        "scope": "subset" if subset else "full",
        "matched": used,
        "unused": remaining,
        "warnings": notes,
    }


def intake(source: Path, dest: Path):
    if source.is_dir():
        candidates = [f for f in source.glob("*.xlsx") if not f.name.startswith("~$")]
        if len(candidates) != 1:
            raise ValueError(f"{source} 需要唯一一份 .xlsx，实际 {len(candidates)}")
        file = candidates[0]
    else:
        file = source
    data = read_bom(file)
    data["references"] = []
    if source.is_dir():
        import pymupdf

        for i, pdf in enumerate(sorted(source.glob("*.pdf")), 1):
            with pymupdf.open(pdf) as doc:
                ref = {
                    "file": pdf.name,
                    "sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
                    "pages": len(doc),
                    "previews": [],
                    "noText": [],
                }
                for n, page in enumerate(doc, 1):
                    if not page.get_text().strip():
                        ref["noText"].append(n)
                    if "原理图" in pdf.stem:
                        image = f"reference-{i}-{n}.png"
                        page.get_pixmap(matrix=pymupdf.Matrix(3, 3)).save(str(dest / image))
                        ref["previews"].append(image)
                data["references"].append(ref)
    return data
