"""Explicit opt-in desktop integration checks. No network or editor for ordinary unit tests."""

import json
import subprocess
import sys
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

from lcflow.__main__ import snapshot
from lcflow.toolchain import ROOT


def call(*args, expected=0):
    result = subprocess.run(
        [sys.executable, "-m", "lcflow", *args],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=1800,
    )
    if result.returncode != expected:
        raise AssertionError(result.stdout + result.stderr)
    return json.loads(result.stdout)


class Live(unittest.TestCase):
    def test_intent_rejects_disconnected_bypass_and_wrong_value(self):
        design = json.loads((ROOT / "examples/meter-ldo.json").read_text(encoding="utf-8"))
        c2 = next(p for p in design["parts"] if p["id"] == "C2")
        c2["pins"]["1"] = "+5V"
        c2["value"] = "100nF"
        with TemporaryDirectory() as tmp:
            spec = Path(tmp) / "bad.json"
            spec.write_text(json.dumps(design), encoding="utf-8")
            result = call("plan", spec, expected=1)
        folder = Path(result["out"])
        issues = json.loads((folder / "intent.json").read_text(encoding="utf-8"))["errors"]
        self.assertEqual({item["id"] for item in issues}, {"I002", "I004"})
        self.assertFalse((folder / "project").exists())

    def test_schematic(self):
        report = call("build", "examples/i2c.json")
        self.assertEqual(report["stage"], "schematic-checked")
        self.assertEqual(len(report["intentChecks"]), 3)
        self.assertEqual(report["clientDrc"], {"sch": True})
        self.assertEqual(report["pins"], 10)

    def test_routed_and_negative(self):
        report = call("build", "examples/meter-ldo.json")
        self.assertEqual(report["stage"], "board-checked")
        self.assertEqual(report["clientDrc"], {"sch": True, "pcb": True})
        self.assertTrue(report["spacing"]["clientPreset"])
        self.assertEqual(report["spacing"]["localClearanceMil"], 10)
        self.assertEqual(report["ratlines"], 0)
        self.assertEqual(report["pins"], 13)
        project = Path(report["project"]).parent
        folder = Path(report["out"])
        spacing = json.loads((folder / "client.json").read_text(encoding="utf-8"))["pcb"]["spacing"]
        self.assertTrue(spacing["rules"])
        self.assertTrue(spacing["nets"])
        design = json.loads((folder / "design.json").read_text(encoding="utf-8"))
        # For editor changes, verify the saved copper without transcribing it into JSON.
        del design["sch"], design["pcb"]["tracks"], design["pcb"]["vias"]
        spec = folder / "review.json"
        spec.write_text(json.dumps(design), encoding="utf-8")
        checked = call("verify", spec, project)
        self.assertEqual(checked["stage"], "board-checked")
        self.assertEqual(checked["intentChecks"], report["intentChecks"])
        self.assertEqual(checked["copper"], report["copper"])
        u1 = next(p for p in design["parts"] if p["id"] == "U1")
        u1["pins"]["4"] = "GND"
        wrong = folder / "intentionally-wrong.json"
        wrong.write_text(json.dumps(design), encoding="utf-8")
        rejected = call("verify", wrong, project, expected=1)
        self.assertFalse(rejected["ok"])
        self.assertEqual(sum("U1.4" in item for item in rejected["differences"]), 2)
        self.assertEqual(report["sha256"], snapshot(project))

    def test_layout(self):
        report = call("layout", "examples/meter-ldo.json", "--fixed", "J1")
        self.assertEqual(report["stage"], "placement-candidate")
        self.assertGreater(report["ratlines"], 0)
        self.assertEqual(set(report["skipped"]), {"D004", "D006"})
