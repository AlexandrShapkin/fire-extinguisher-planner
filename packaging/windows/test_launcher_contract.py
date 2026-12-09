"""Focused tests for the frozen worker bridge.

These tests cover argument preservation only; they do not claim a Windows
frozen build or execute a placement calculation.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


MODULE_PATH = Path(__file__).with_name("launcher.py")
sys.path.insert(0, str(MODULE_PATH.parents[2] / "src"))
SPEC = importlib.util.spec_from_file_location("packaging_windows_launcher", MODULE_PATH)
assert SPEC and SPEC.loader
launcher = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(launcher)


class FrozenWorkerContractTests(unittest.TestCase):
    def test_preview_dispatch_preserves_source_arguments(self) -> None:
        arguments = ["source", "output", "demo.dxf", "1", "null"]
        with patch.object(sys, "argv", ["planner", "--preview-worker", *arguments]):
            with patch("fire_planner.local.preview_worker.main", return_value=0) as worker:
                self.assertEqual(launcher.main(), 0)
        worker.assert_called_once_with(arguments)

    def test_preserves_producer_arguments_for_place_dispatch(self) -> None:
        producer_arguments = [
            "source.dxf",
            "--trace", "trace.json",
            "--trace-review", "approval.json",
            "--attributes-json", "attributes.json",
            "--profile-json", "profile.json",
        ]
        with patch.object(launcher, "_manual_contract_available", return_value=True):
            with patch("fire_planner.__main__.main", return_value=0) as cli:
                self.assertEqual(launcher._manual_place_worker(producer_arguments), 0)
        cli.assert_called_once_with(["place", *producer_arguments])

    def test_absent_manual_contract_fails_closed(self) -> None:
        with patch.object(launcher, "_manual_contract_available", return_value=False):
            with self.assertRaisesRegex(SystemExit, "MANUAL_CLI_UNAVAILABLE"):
                launcher._manual_place_worker(["source.dxf"])


if __name__ == "__main__":
    unittest.main()
