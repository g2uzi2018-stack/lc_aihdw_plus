import contextlib
import json
import subprocess
import unittest
from copy import deepcopy
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from lcflow.__main__ import local_checks, main, prepare_copy, verify
from lcflow.bom import compare_bom, parse_rows
from lcflow.checks import (
    check_build,
    check_placement,
    compare,
    compare_routing,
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
    pcb["spacing"] = {"preset": "test", "rules": {"test": {}}}
    pcb["drc"] = {"state": "passed", "totalCount": 0, "failedItems": 0, "violations": []}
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

    def test_rotated_designator(self):
        self.d["silk"]["U1"].append(90)
        validate(self.d)
        self.assertIn("U1", compare(self.d, self.export)[0][0])
        self.export["silk"][0]["angle"] = -270
        self.assertEqual(compare(self.d, self.export)[0], [])
        for angle in (True, 45, "90"):
            self.d["silk"]["U1"][2] = angle
            with self.assertRaises(ValueError):
                validate(self.d)

    def test_incomplete_client_drc(self):
        for key, value in [("state", "incomplete"), ("state", "failed"), ("failedItems", 1),
                             ("totalCount", 1), ("violations", [{}]), ("failedItems", False),
                             ("totalCount", None), ("violations", None)]:
            export = deepcopy(self.export)
            export["pcb"]["drc"][key] = value
            self.assertTrue(compare(self.d, export)[0])

    def test_routing_multisets(self):
        pcb = self.d["pcb"]
        actual = {
            "copperLayers": 2,
            "arcs": 0, "specialVias": 0, "vias": deepcopy(pcb["vias"]),
            "tracks": [
                {**item, "points": [b, a]}
                for item in pcb["tracks"]
                for a, b in zip(item["points"], item["points"][1:])
            ],
        }
        self.assertEqual(compare_routing(pcb, actual), [])
        self.assertEqual(compare_routing({}, actual), [])
        self.assertTrue(compare_routing({"vias": []}, actual))
        for key in ("arcs", "specialVias", "inner"):
            self.assertTrue(compare_routing({}, {**actual, key: 1}))
        for kind, key in [("tracks", "width"), ("tracks", "layer"), ("vias", "drill"), ("vias", "diameter")]:
            altered = deepcopy(actual)
            altered[kind][0][key] += 1
            self.assertEqual(len(compare_routing(pcb, altered)), 2)
        actual["tracks"].append(actual["tracks"][0])
        self.assertIn("多出 1", compare_routing(pcb, actual)[0])

    def test_extraction_checks_real_layers_and_undeclared_copper(self):
        actual = {"tracks": [{"net": "GND", "layer": 1, "width": 11.811, "points": [[0, 0], [1, 1]]}],
                  "vias": [{"net": "GND", "at": [0, 0], "diameter": 24.0158, "drill": 12.0078}],
                  "arcs": 0, "specialVias": 0, "inner": 0, "copperLayers": 2}
        self.assertFalse(compare_routing({}, actual, design_nets={"GND"}))
        for count in (None, 4):
            self.assertIn("铜层数", str(compare_routing({}, {**actual, "copperLayers": count})))
        for kind in ("tracks", "vias"):
            for net in ("", None, "NC", "STRAY"):
                issues = compare_routing({}, {**actual, kind: [{"net": net}]}, design_nets={"GND"})
                self.assertIn(f"{kind}[0]", issues[0])
        expected = deepcopy(actual)
        expected["tracks"][0]["width"] += 1e-13
        expected["vias"][0]["diameter"] += 1e-13
        expected["vias"][0]["drill"] += 1e-13
        self.assertFalse(compare_routing(expected, actual))
        for key, value in [("points", [[0, 0], [0, 0]]), ("points", [[0, 0]]), ("width", False),
                           ("layer", True), ("points", [[False, 0], [1, 1]])]:
            broken = deepcopy(actual)
            broken["tracks"][0][key] = value
            self.assertTrue(compare_routing({}, broken))
        del actual["tracks"][0]["net"]
        self.assertIn("无法复用", str(compare_routing(expected, actual)))

    def test_placement_keeps_both_native_errors(self):
        with patch("lcflow.__main__.skill", side_effect=[RuntimeError("ERC"), RuntimeError("DRC")]):
            self.assertEqual(local_checks(self.d, Path("."), {"warnings": []}, True), ["ERC", "DRC"])

    def test_incomplete_native_results_keep_both_failures(self):
        for erc in ("", "{}", subprocess.TimeoutExpired("erc.js", 900)):
            with self.subTest(erc=erc), patch("lcflow.__main__.skill", side_effect=[erc, "{"]):
                failures = local_checks(self.d, Path("."), {"warnings": []}, False)
                self.assertEqual(len(failures), 2)
                self.assertIn("erc.json", failures[0])
                self.assertIn("drc.json", failures[1])

    def test_verify_placement_preserves_positions_and_rejects_other_violations(self):
        self.d["pcb"]["mode"] = "placed-only"
        with self.assertRaisesRegex(ValueError, "走线"):
            validate(self.d, verify=True)
        self.d.pop("bottomPlane")
        self.d["pcb"].update(tracks=[], vias=[])
        validate(self.d, verify=True)
        self.export["pours"] = []
        pcb = self.export["pcb"]
        pcb["passed"] = False
        pcb["ratlines"]["total"] = 1
        pcb["drc"].update(state="failed", totalCount=1, violations=[{"errorType": "No Connection"}])
        self.assertEqual(compare(self.d, self.export)[0], [])
        self.export["placements"][0]["x"] += 1
        self.assertIn("位姿", compare(self.d, self.export)[0][0])
        pcb["drc"]["violations"][0]["errorType"] = "Clearance"
        self.assertIn("违规", compare(self.d, self.export)[0][0])

    def test_fixed_part(self):
        self.d.pop("bottomPlane")
        self.d["pcb"].update(mode="placed-only", tracks=[], vias=[])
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

    def test_verify_never_writes_reports_inside_source(self):
        with TemporaryDirectory() as tmp, patch("lcflow.__main__.ROOT", Path(tmp)):
            index = Path(tmp) / "board.eprj3"
            index.touch()
            for source in (index, index.parent):
                for options in ([], ["--out", str(index.parent / "result")]):
                    with contextlib.redirect_stdout(StringIO()) as output:
                        self.assertEqual(main(["verify", "absent.json", str(source), *options]), 1)
                    self.assertIn("输出目录", json.loads(output.getvalue())["error"])
                    self.assertEqual(list(index.parent.iterdir()), [index])

    def test_report_write_failure_preserves_original_error_on_stdout(self):
        with (
            TemporaryDirectory() as tmp,
            patch("lcflow.__main__.dump", side_effect=OSError("disk full")),
            contextlib.redirect_stdout(StringIO()) as output,
        ):
            self.assertEqual(main(["build", "absent.json", "--out", tmp + "/result"]), 1)
            report = json.loads(output.getvalue())
            self.assertFalse(report["ok"])
            self.assertIn("absent.json", report["error"])
            self.assertIn("disk full", report["error"])

    def test_incomplete_client_drc_still_collects_native_results(self):
        del self.export["pcb"]["drc"]["state"]
        self.export["images"] = ["iVBORw0KGgo="] * 2
        summary = {"command": "verify", "warnings": []}
        with (
            TemporaryDirectory() as tmp,
            patch("lcflow.__main__.invoke", return_value=self.export),
            patch("lcflow.__main__.skill", side_effect=[RuntimeError("ERC"), RuntimeError("DRC")]),
        ):
            folder = Path(tmp)
            (folder / "project").mkdir()
            (folder / "project/test.eprj3").touch()
            with self.assertRaisesRegex(ValueError, "DRC 未完整执行"):
                verify(self.d, folder, summary)
            self.assertEqual(summary["nativeFailures"], ["ERC", "DRC"])
            self.assertIsNone(summary["pcbDrc"]["state"])
            self.assertNotIn("stage", summary)

    def test_native_failure_cannot_be_overridden_by_diagnosis(self):
        summary = {"command": "verify", "warnings": []}
        self.export["images"] = ["iVBORw0KGgo="] * 2
        self.export["pcb"]["routing"] = {
            "copperLayers": 2,
            "tracks": self.d["pcb"].pop("tracks"), "vias": self.d["pcb"].pop("vias"),
            "arcs": 0, "specialVias": 0,
        }
        evidence = dict(pins=[], pads=0, mirrors=[], shorts=[], slots=[], errors=[])
        with (
            TemporaryDirectory() as tmp,
            patch("lcflow.__main__.invoke", return_value=self.export),
            patch("lcflow.__main__.diagnose", return_value=evidence),
            patch("lcflow.__main__.skill", side_effect=[
                RuntimeError("erc.json E001"),
                '{"mode":"routed","errors":0,"skipped":[],"counts":{"tracks":27},"findings":[{"code":"D010"}]}',
            ]) as skill,
        ):
            folder = Path(tmp)
            (folder / "project").mkdir()
            (folder / "project/test.eprj3").touch()
            with self.assertRaisesRegex(ValueError, "erc.json E001"):
                verify(self.d, folder, summary, diagnostics=True)
            self.assertEqual([c.args[0] for c in skill.call_args_list], ["erc.js", "drc.js"])
            self.assertIn("--routed", skill.call_args_list[-1].args)
            self.assertEqual(summary["warnings"], [{"code": "D010"}])
            self.assertNotIn("stage", summary)
            self.assertEqual(read_json(folder / "diagnostics.json"), evidence)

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
