import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from lcflow.diagnostics import _pin_tip, diagnose, read_docs


def _fmt(head: dict, body: dict | None = None, *, trailing_pipe: bool = True) -> str:
    head_s = json.dumps(head, ensure_ascii=False, separators=(",", ":"))
    body_s = "" if body is None else json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return f"{head_s}||{body_s}" + ("|" if trailing_pipe else "")


class ReadDocsTests(unittest.TestCase):
    def test_dochead_isolation_replay_update_and_delete(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.esch2"
            content = "\ufeff" + "\n".join(
                [
                    _fmt({"type": "DOCHEAD", "ticket": 1}, {"docType": "SYMBOL", "uuid": "sym1"}),
                    _fmt({"type": "PIN", "ticket": 2, "id": "e1"}, {"x": -10, "y": 0}),
                    _fmt({"type": "ATTR", "ticket": 3, "id": "a1"}, {"parentId": "e1", "key": "Pin Number", "value": "1"}),
                    _fmt({"type": "DOCHEAD", "ticket": 4}, {"docType": "SYMBOL", "uuid": "sym2"}),
                    # Same (type, id) in a different DOCHEAD must stay isolated.
                    _fmt({"type": "PIN", "ticket": 5, "id": "e1"}, {"x": 99, "y": 0}),
                    _fmt({"type": "PIN", "ticket": 6, "id": "e1"}, None),  # delete in sym2 only
                    _fmt({"type": "ATTR", "ticket": 7, "id": "empty"}, {}),  # explicit {} kept
                    _fmt({"type": "DOCHEAD", "ticket": 8}, {"docType": "SCH_PAGE", "uuid": "page1"}),
                    _fmt({"type": "WIRE", "ticket": 9, "id": "w1"}, {"locked": False}),
                    _fmt({"type": "WIRE", "ticket": 10, "id": "w1"}, {"locked": True}),  # update
                    _fmt({"type": "WIRE", "ticket": 11, "id": "w2"}, {"locked": False}),
                    _fmt({"type": "WIRE", "ticket": 12, "id": "w2"}, None, trailing_pipe=False),  # delete without pipe
                ]
            )
            path.write_text(content, encoding="utf-8")
            docs = read_docs(path)
            self.assertEqual(list(docs), ["sym1", "sym2", "page1"])
            self.assertEqual(docs["sym1"]["entries"][("PIN", "e1")], {"x": -10, "y": 0})
            self.assertNotIn(("PIN", "e1"), docs["sym2"]["entries"])
            self.assertEqual(docs["sym2"]["entries"][("ATTR", "empty")], {})
            self.assertEqual(docs["page1"]["entries"][("WIRE", "w1")], {"locked": True})
            self.assertNotIn(("WIRE", "w2"), docs["page1"]["entries"])

    def test_rejects_bad_records_and_bad_inputs(self):
        bad_lines = [
            '{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"s1"}|\n{"type":"WIRE","id":"w1"}||{bad}|',
            '{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"s1"}|\n{"type":"WIRE","id":"w1"}||123|',
            '{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"s1"}|\nno_separator_line|',
            '{"type":"WIRE","id":"w1"}||{}|',  # before DOCHEAD
            '{"type":"DOCHEAD"}|||',  # empty DOCHEAD
            '{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"s1","x":NaN}|',
            '{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"s1"}|\n{"type":"WIRE","id":"w1"}||{"a":1,"a":2}|',
            "",
        ]
        with TemporaryDirectory() as tmp:
            for idx, text in enumerate(bad_lines):
                p = Path(tmp) / f"bad_{idx}.esch2"
                p.write_text(text, encoding="utf-8")
                with self.subTest(idx=idx), self.assertRaises(ValueError):
                    read_docs(p)



class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = Path(folder.name)
        self.design = {"parts": [{"id": "R1", "pins": {"1": "PA1", "2": "NC"}}],
                       "aliases": [["PA1", "ADC_IN"]], "pcb": {}}
        self.sch = [
            ("DOCHEAD", "", dict(uuid="symbol", docType="SYMBOL")),
            ("META", "m", dict(docType=2)),
            ("PIN", "p1", dict(x=-35, y=10)),
            ("PIN", "p2", dict(x=0, y=0)),
            self.attr("p1", "Pin Number", "1"),
            self.attr("p2", "Pin Number", "2"),
            ("DOCHEAD", "", dict(uuid="flag", docType="SYMBOL")),
            ("META", "m", dict(docType=22)),
            ("PIN", "p1", dict(x=-10, y=0)),
            ("PIN", "p2", dict(x=10, y=0)),
            ("DOCHEAD", "", dict(uuid="sheet", docType="SCH_PAGE")),
            ("COMPONENT", "r", dict(x=500, y=400, rotation=90, isMirror=True)),
            self.attr("r", "Symbol", "symbol"), self.attr("r", "Designator", "R1"),
            self.attr("r-p2", "NO_CONNECT", "yes"),
            ("COMPONENT", "s", dict(x=600, y=365)),
            self.attr("s", "Symbol", "flag"),
            ("WIRE", "a", {}), self.attr("a", "NET", "ADC_IN"),
            ("WIRE", "b", {}), self.attr("b", "NET", "PA1"),
            ("LINE", "l1", dict(lineGroup="a", startX=510, startY=365, endX=590, endY=365)),
            ("LINE", "l2", dict(lineGroup="b", startX=610, startY=365, endX=640, endY=365)),
        ]
        self.slot = dict(num="1", relativeAngle=90, padOffsetX=2, padOffsetY=-1,
                         defaultPad=dict(padType="OVAL", width=32, height=64),
                         hole=dict(holeType="SLOT", width=40, height=14))
        self.pcb = [
            ("DOCHEAD", "", dict(uuid="fp", docType="FOOTPRINT")),
            ("PAD", "a", self.slot), ("PAD", "b", dict(num="1")), ("PAD", "c", dict(num="2")),
            ("DOCHEAD", "", dict(uuid="pcb", docType="PCB")),
            ("COMPONENT", "r", dict(layerId=1)),
            self.attr("r", "Designator", "R1"), self.attr("r", "Footprint", "fp"),
            self.pad("a", "1", "PA1"), self.pad("b", "1", "PA1"), self.pad("c", "2", ""),
        ]

    @staticmethod
    def attr(parent, key, value):
        return "ATTR", f"{parent}:{key}", dict(parentId=parent, key=key, value=value)

    @staticmethod
    def pad(pid, num, net):
        return "PAD_NET", json.dumps(["PAD_NET", "r", num, pid]), dict(padNet=net)

    def check(self, *, sch=(), pcb=()):
        for ext, rows in [("esch2", self.sch + list(sch)), ("epcb2", self.pcb + list(pcb))]:
            if ext == "esch2":
                rows = [(kind, rid, {"yAxisDirection": "up", **b}
                         if kind in ("PIN", "LINE", "COMPONENT") and b is not None else b)
                        for kind, rid, b in rows]
            content = "\n".join(_fmt({"type": kind, "id": rid}, b) for kind, rid, b in rows)
            (self.project / ("test." + ext)).write_text(content, encoding="utf-8")
        return diagnose(self.project, self.design)

    def test_explicit_axes_and_fractional_pin_locations(self):
        component, pin = dict(x=100.1, y=200.2), dict(x=0.2, y=0.1)
        with self.assertRaisesRegex(ValueError, "Y 轴"):
            _pin_tip(component, pin)
        pin["yAxisDirection"] = "up"
        self.assertEqual(_pin_tip(component, pin), (100.3, 200.3))
        for kind in ("LINE", "COMPONENT"):
            row = next(r for r in self.sch if r[0] == kind)
            with self.assertRaisesRegex(ValueError, "Y 轴"):
                self.check(sch=[(kind, row[1], {**row[2], "yAxisDirection": "down"})])
        self.assertFalse(self.check(pcb=[("COMPONENT", "r", dict(layerId=1, angle=45))])["errors"])

    def test_rotate_then_mirror(self):
        # Hardware probe with local (-35, 10) at (500, 400). Reverse order swaps 90/270.
        for angle, mirror, x, y in [(0, False, 465, 410), (0, True, 535, 410),
                                    (90, True, 510, 365), (180, True, 465, 390), (270, True, 490, 435)]:
            comp = ("COMPONENT", "r", dict(x=500, y=400, rotation=angle, isMirror=mirror))
            wire = ("LINE", "l1", dict(lineGroup="a", startX=x, startY=y, endX=590, endY=365))
            report = self.check(sch=[comp, wire])
            self.assertEqual(report["errors"], [])
            self.assertEqual(report["pins"][0]["at"], [x, y])
            self.assertEqual(report["mirrors"], ["R1"] if mirror else [])
        self.assertTrue(self.check(sch=[comp])["errors"])

    def test_short_requires_declared_pair_and_real_endpoints(self):
        report = self.check()
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["shorts"][0]["nets"], ["ADC_IN", "PA1"])
        self.assertEqual(report["pins"][0]["rawNet"], "ADC_IN")
        self.assertTrue(self.check(sch=[("LINE", "l2", None)])["errors"])
        self.assertTrue(self.check(sch=[("COMPONENT", "s", None)])["errors"])
        for pairs in [[], [["other", "PA1"]], [["NC", "PA1"]], [["PA1", "ADC_IN"]] * 2]:
            self.design["aliases"] = pairs
            self.assertTrue(self.check()["errors"])
        self.design["aliases"] = [["ADC_IN", "PA1"]]
        self.design["parts"][0]["pins"]["2"] = "ADC_IN"
        self.assertIn("唯一设计网络", str(self.check()["errors"]))

    def test_nc_and_wire_conflicts(self):
        self.assertTrue(self.check()["pins"][1]["nc"])
        self.assertTrue(self.check(sch=[("ATTR", "r-p2:NO_CONNECT", None)])["errors"])
        for x, y in [(500, 400), (510, 365)]:
            line = ("LINE", "l3", dict(lineGroup="b", startX=x, startY=y, endX=x+5, endY=y))
            self.assertTrue(self.check(sch=[line])["errors"])
        self.assertTrue(self.check(pcb=[self.pad("c", "2", "PA1")])["errors"])

    def test_wire_through_nc_pin_or_short_tip_is_ambiguous(self):
        for x, y in [(500, 400), (590, 365), (510, 365)]:
            line = ("LINE", "l3", dict(lineGroup="b", startX=x, startY=y-5, endX=x, endY=y+5))
            self.assertIn("线段中间", str(self.check(sch=[line])["errors"]))
        # A crossing away from symbol tips is not a junction.
        line = ("LINE", "l3", dict(lineGroup="b", startX=520, startY=360, endX=520, endY=370))
        self.assertEqual(self.check(sch=[line])["errors"], [])

    def test_same_number_pads_must_all_match_literally(self):
        report = self.check()
        self.assertEqual(report["pads"], 3)
        self.assertEqual(report["pins"][0]["padNets"], ["PA1", "PA1"])
        # A different logical number changes the record ID but reuses the physical pad.
        self.assertIn("重复 PAD_NET", str(self.check(pcb=[self.pad("b", "2", "")])["errors"]))
        delete = (*self.pad("b", "1", "")[:2], None)
        for rows in [[delete], [self.pad("b", "1", "ADC_IN")], [delete, self.pad("b", "2", "")],
                     [self.pad("extra", "1", "PA1")]]:
            self.assertTrue(self.check(pcb=rows)["errors"])

    def test_slot_rotation_offsets_and_short_axis_drill(self):
        self.assertEqual(self.check()["slots"][0]["axisMarginsMil"], [7.0, 11.0])
        self.slot["hole"]["height"] = 8
        self.assertIn("minDrill", str(self.check()["errors"]))
        self.design["pcb"]["rules"] = {"minDrill": 8}
        self.assertEqual(self.check()["errors"], [])
        self.slot["padOffsetX"] = 13
        self.assertIn("余量为负", str(self.check()["errors"]))
        self.slot["relativeAngle"] = 45
        self.assertIsNone(self.check()["slots"][0]["axisMarginsMil"])

    def test_unsupported_inputs(self):
        self.assertTrue(self.check(sch=[self.attr("a", "_NETLABEL_", "VCC")])["errors"])
        self.assertTrue(self.check(pcb=[("COMPONENT", "r", dict(layerId=2))])["errors"])
        with self.assertRaises(ValueError):
            self.check(sch=[("COMPONENT", "r", dict(x=0, y=0, rotation=45))])
        self.design["aliases"] = [["only_one"]]
        with self.assertRaises(ValueError):
            self.check()

    def test_extra_missing_and_duplicate_records(self):
        for change in [
            [("COMPONENT", "r", None)],
            [self.attr("r", "Designator", "X1")],
            [("COMPONENT", "x", dict(x=100, y=100)),
             self.attr("x", "Designator", "R1"), self.attr("x", "Symbol", "symbol")],
        ]:
            self.assertTrue(self.check(sch=change)["errors"])
        self.sch.insert(1, ("PIN", "p3", dict(x=20, y=0)))
        self.sch.insert(2, self.attr("p3", "Pin Number", "2"))
        self.assertIn("重复脚号", str(self.check()["errors"]))

    def test_power_flag_and_two_hop_alias(self):
        self.sch[:0] = [
            ("DOCHEAD", "", dict(uuid="supply", docType="SYMBOL")),
            ("META", "m", dict(docType=18)),
        ]
        self.sch.extend([
            ("COMPONENT", "power", dict(x=640, y=365)), self.attr("power", "Symbol", "supply"),
            self.attr("power", "Global Net Name", "PA1"),
            ("COMPONENT", "s2", dict(x=650, y=365)), self.attr("s2", "Symbol", "flag"),
            ("WIRE", "c", {}), self.attr("c", "NET", "FINAL"),
            ("LINE", "l3", dict(lineGroup="c", startX=660, startY=365, endX=670, endY=365)),
        ])
        self.design["aliases"].append(["PA1", "FINAL"])
        self.assertEqual(self.check()["errors"], [])
        self.assertIn("电源标识", str(self.check(sch=[self.attr("power", "Global Net Name", "X")])["errors"]))
        self.design["parts"][0]["pins"]["2"] = "FINAL"
        self.assertIn("唯一设计网络", str(self.check()["errors"]))
