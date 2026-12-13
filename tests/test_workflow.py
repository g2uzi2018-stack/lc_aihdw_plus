import contextlib
import unittest
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from lcflow.__main__ import main, prepare_copy
from lcflow.bom import compare_bom, parse_rows
from lcflow.checks import (
    check_build,
    check_placement,
    compare,
    match_library,
    read_json,
    unique,
    validate,
)
from lcflow.toolchain import ROOT, envelope


def example():
    return read_json(ROOT / "examples/meter-ldo.json")


def fixture(d):
    components = {}
    placements = []
    for p in d["parts"]:
        ref = p["id"]
        props = {
            "Designator": ref,
            "Supplier Part": p["lcsc"],
            "Value": p.get("value"),
            "DeviceName": p["ic"],
            "FootprintName": p["package"],
        }
        components[ref] = {
            "props": props,
            "pinInfoMap": {n: {"net": "" if net == "NC" else net} for n, net in p["pins"].items()},
        }
        x, y, angle = d["pcb"]["place"][ref]
        placements.append(
            {"ref": ref, "x": x, "y": y, "angle": angle - 360, "layer": 1, "locked": ref == "J1"}
        )
    data = {"raw": {"components": components}, "passed": True, "errors": []}
    pcb = deepcopy(data)
    pcb["ratlines"] = {"items": [], "hasMore": False, "total": 0}
    return {
        "sch": data,
        "pcb": pcb,
        "placements": placements,
        "pours": [{"net": "GND", "layer": 2, "regions": 1}],
        "silk": [
            {"ref": ref, "x": x, "y": y, "angle": 0, "visible": True}
            for ref, (x, y) in d["silk"].items()
        ],
    }


class Workflow(unittest.TestCase):
    def setUp(self):
        self.d = example()
        self.export = fixture(self.d)

    def test_examples(self):
        for p in (ROOT / "examples").glob("*.json"):
            validate(read_json(p))
        issues, bom = compare(self.d, self.export)
        self.assertEqual((issues, len(bom)), ([], 4))

    def test_duplicate_json_keys(self):
        with self.assertRaises(ValueError):
            unique([("1", "GND"), ("1", "+5V")])

    def test_intent_must_have_real_rails(self):
        for powers in [{}, {"GND": "down"}, {"3V3": "up", "AGND": "down"}]:
            with self.subTest(powers=powers), self.assertRaisesRegex(ValueError, "powers"):
                validate({**self.d, "powers": powers})
        for expect in ({"decouplign": True}, {"decoupling": "false"}):
            with self.subTest(expect=expect), self.assertRaisesRegex(ValueError, "expect"):
                validate({**self.d, "expect": expect})

    def test_verify_accepts_saved_routing_but_requires_placement(self):
        del self.d["pcb"]["tracks"]
        with self.assertRaisesRegex(ValueError, "走线"):
            validate(self.d)
        del self.d["sch"]
        validate(self.d, verify=True)
        del self.d["pcb"]["place"]["C1"]
        with self.assertRaisesRegex(ValueError, "位号"):
            validate(self.d, verify=True)

    def test_bad_design(self):
        for key, value in [
            ("name", "../old"),
            ("pcbName", "../old"),
            ("parts", []),
            ("pcb", {"mode": "placed-only"}),
            ("bottomPlane", {"net": "GND", "inset": 0}),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate({**self.d, key: value})

    def test_library_pin_mismatch(self):
        p = self.d["parts"][0]
        with self.assertRaisesRegex(ValueError, "脚号"):
            match_library(self.d, {p["lcsc"]: {**p, "pins": {"1": "IN"}}})

    def test_wrong_parts_on_either_side(self):
        for kind in ("sch", "pcb"):
            for attr in ("Supplier Part", "DeviceName", "FootprintName", "Value"):
                with self.subTest(kind=kind, attr=attr):
                    export = deepcopy(self.export)
                    export[kind]["raw"]["components"]["C1"]["props"][attr] = "wrong"
                    self.assertTrue(compare(self.d, export)[0])

    def test_nc_connection_missing_pin_and_swap(self):
        for num, net in [("4", "GND"), ("1", "GND"), ("1", None), ("6", "")]:
            export = deepcopy(self.export)
            pins = export["pcb"]["raw"]["components"]["U1"]["pinInfoMap"]
            if net is None:
                del pins[num]
            else:
                pins[num] = {"net": net}
            self.assertIn("U1." + num, compare(self.d, export)[0][0])

    def test_repeated_and_missing_refs(self):
        comps = self.export["sch"]["raw"]["components"]
        comps["X"] = comps["U1"]
        del comps["C1"]
        self.assertEqual(len(compare(self.d, self.export)[0]), 2)

    def test_stale_placement_and_silk(self):
        self.export["placements"][0]["x"] += 1
        self.export["silk"][0]["visible"] = False
        self.assertEqual(len(compare(self.d, self.export)[0]), 2)

    def test_fixed_part(self):
        self.d.pop("bottomPlane")
        self.export["pours"] = []
        self.assertFalse(compare(self.d, self.export, fixed={"J1"})[0])
        for key, value in [("locked", False), ("x", 99), ("angle", 90)]:
            export = deepcopy(self.export)
            export["placements"][-1][key] = value
            self.assertTrue(compare(self.d, export, fixed={"J1"})[0])
        self.export["pours"] = [{"net": "GND"}]
        self.assertTrue(compare(self.d, self.export, fixed={"J1"})[0])

    def test_candidate_has_no_copper(self):
        report = {
            "errors": 0,
            "mode": "placed-only",
            "skipped": ["D004", "D006"],
            "counts": {"pours": 0, "tracks": 0, "vias": 0},
        }
        check_placement(report)
        for key in report["counts"]:
            altered = deepcopy(report)
            altered["counts"][key] = 1
            with self.assertRaises(ValueError):
                check_placement(altered)
        with self.assertRaises(ValueError):
            check_placement({**report, "skipped": ["D004", "D006", "D013"]})

    def test_ratline_and_empty_plane(self):
        self.export["pcb"]["ratlines"]["total"] = 1
        self.export["pours"][0]["regions"] = 0
        self.assertEqual(len(compare(self.d, self.export)[0]), 2)

    def test_cli_and_drc_fail_closed(self):
        for data in ('{"ok":false,"value":true}', '{"ok":true}', "{}"):
            with self.assertRaises(RuntimeError):
                envelope(data)
        for kind in ("sch", "pcb"):
            for key, val in [("passed", False), ("errors", [{"type": "warn"}])]:
                e = deepcopy(self.export)
                e[kind][key] = val
                self.assertTrue(compare(self.d, e)[0])

    def test_misreported_build(self):
        with self.assertRaises(ValueError):
            check_build(
                {"validate": {"errors": []}, "erc": {"errors": []}, "audit": {"ok": False}}, True
            )

    def test_existing_dir_untouched(self):
        with TemporaryDirectory() as t, contextlib.redirect_stdout(StringIO()):
            flag = Path(t) / "summary.json"
            flag.write_text("original")
            self.assertEqual(main(["build", "absent.json", "--out", t]), 1)
            self.assertEqual(flag.read_text(), "original")

    def test_copy_is_independent(self):
        with TemporaryDirectory() as t:
            source = Path(t) / "src"
            source.mkdir()
            index = source / "a.eprj3"
            index.write_text("original")
            dest = Path(t) / "new"
            prepare_copy(index, dest)
            (dest / index.name).write_text("change")
            self.assertEqual(index.read_text(), "original")
            with self.assertRaises(ValueError):
                prepare_copy(source, source / "child")


class Intake(unittest.TestCase):
    header = ("编号", "位号", "数量", "封装", "值", "商品编号")

    def test_full_vs_subset(self):
        data = parse_rows([self.header, [1, "C1,C2", 2, "C0603", "1uF", "C15849"]])
        data["sha256"] = "test"
        d = {"parts": [example()["parts"][1]]}
        with self.assertRaises(ValueError):
            compare_bom(d, data)
        self.assertEqual(compare_bom(d, data, True)["unused"], ["C2"])
        d["parts"][0]["lcsc"] = "C123"
        with self.assertRaises(ValueError):
            compare_bom(d, data, True)

    def test_units_and_common_library(self):
        data = parse_rows(
            [
                ["标题"],
                self.header,
                [1, "U4（U4.1,U4.2）", 1, "TSSOP", "LM324", "C123"],
                [2, "M1，M2", 2, "M3", "M3", "常用库"],
                [None, "\\"],
            ]
        )
        self.assertEqual([p["id"] for p in data["parts"]], ["U4", "M1", "M2"])
        self.assertEqual(len(data["unresolved"]), 1)

    def test_bom_rejects_count_duplicate_and_empty(self):
        for refs, count in [("R1,R2", 1), ("R1,r1", 2), ("", 1), ("U4（U4.1,U3.2）", 1)]:
            with self.assertRaises(ValueError):
                parse_rows([self.header, [1, refs, count, "0603", "1k", "C123"]])
