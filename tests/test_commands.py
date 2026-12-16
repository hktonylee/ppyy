import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from ppyy import command, run


class CommandTests(TestCase):
    def test_run_forwards_options(self):
        result = run(sys.executable, "-c", "print(42)", capture_output=True, text=True)
        self.assertEqual(result.stdout, "42\n")

    @patch("ppyy.sys.version_info", (3, 6))
    def test_legacy_subprocess_options(self):
        result = run(sys.executable, "-c", "print(42)", capture_output=True, text=True)
        self.assertEqual(result.stdout, "42\n")
        with patch("subprocess.run") as invoke:
            run("echo")
            invoke.assert_called_once_with(("echo",), check=True)
        with self.assertRaises(ValueError):
            run("echo", capture_output=True, stdout=subprocess.PIPE)

    @patch("ppyy.sys.version_info", (3, 10))
    def test_modern_subprocess_options(self):
        with patch("subprocess.run") as invoke:
            run("echo", text=True, capture_output=True)
            invoke.assert_called_once_with(
                ("echo",), check=True, text=True, capture_output=True
            )

    def test_run_checks_exit_status(self):
        with self.assertRaises(subprocess.CalledProcessError):
            run(sys.executable, "-c", "raise SystemExit(1)")

    def test_command_defers_execution(self):
        with patch("subprocess.run") as invoke:
            action = command("echo", "two words")
            invoke.assert_not_called()
            self.assertIs(action(), invoke.return_value)
            invoke.assert_called_once_with(("echo", "two words"), check=True)
