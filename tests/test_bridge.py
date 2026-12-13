import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from lcflow.toolchain import LOCK, check_tools, fetch_revision, report_failure, session


class Bridge(unittest.TestCase):
    def test_cli_errors_reference_full_report(self):
        log = Path("drc.json")
        self.assertIsNone(report_failure(log, "unexpected output"))
        data = '{"errors":1,"findings":[{"level":"warn"},{"level":"error","code":"D001","msg":"gap"}]}'
        self.assertEqual(report_failure(log, data), "drc.json 共 1 条错误。D001 gap")
        self.assertIn("I002", report_failure(log, '{"errors":[{"id":"I002","msg":"rail"}]}'))

    def test_drawing_only_needs_eprj3(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            scripts = root / "skills/easyeda-eprj3/scripts"
            (scripts.parent / ".git").mkdir(parents=True)
            repo, revision = LOCK["skills/easyeda-eprj3"]
            with (
                patch("lcflow.toolchain.TOOLS", root),
                patch("lcflow.toolchain.SCRIPTS", scripts),
                patch("lcflow.toolchain.run", side_effect=[revision, "", revision, ""]),
            ):
                self.assertEqual(check_tools(), {repo: revision})
                with self.assertRaisesRegex(RuntimeError, "缺少"):
                    check_tools(extras=True)

    def test_install_retries_same_commit(self):
        with (
            patch("lcflow.toolchain.run", side_effect=[RuntimeError("TLS EOF"), ""]) as run,
            patch("lcflow.toolchain.time.sleep"),
        ):
            fetch_revision("temp", "pinned")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0], run.call_args_list[1])

    def test_open_failure_does_not_close_unknown_session(self):
        with patch("lcflow.toolchain.cli", return_value={}) as cli:
            with self.assertRaises(RuntimeError), session():
                self.fail("missing session")
            self.assertEqual(cli.call_count, 1)

    def test_own_session_closed_on_error(self):
        with patch(
            "lcflow.toolchain.cli",
            side_effect=[{"sessionId": "own", "headless": True}, {"status": "closed"}],
        ) as cli:
            with self.assertRaisesRegex(ValueError, "original"), session():
                raise ValueError("original")
            cli.assert_called_with("session", "close", "--session", "own", "--destroy", "true")

    def test_close_failure_does_not_mask_primary(self):
        stderr = io.StringIO()
        with (
            patch(
                "lcflow.toolchain.cli",
                side_effect=[{"sessionId": "own", "headless": True}, RuntimeError("close failed")],
            ),
            contextlib.redirect_stderr(stderr),
            self.assertRaisesRegex(ValueError, "original"),
            session(),
        ):
            raise ValueError("original")
        self.assertIn("close failed", stderr.getvalue())
