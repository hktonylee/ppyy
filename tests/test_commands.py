import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from ppyy import command, run, run_powershell, run_shell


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

    def test_run_shell(self):
        result = run_shell(
            'value="two words" && echo "$value"', capture_output=True, text=True
        )
        self.assertEqual(result.stdout, "two words\n")
        with self.assertRaises(subprocess.CalledProcessError):
            run_shell("exit 2")

    def test_run_shell_arguments(self):
        result = run_shell(
            b'echo "$1:$2"',
            "-y",
            "two words",
            shell="/bin/sh",
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.stdout, "-y:two words\n")

    def test_run_powershell(self):
        script = 'Write-Output "two words"'
        with patch("subprocess.run") as invoke:
            self.assertIs(run_powershell(script, timeout=5), invoke.return_value)
            invoke.assert_called_once_with(
                ("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script),
                check=True,
                timeout=5,
            )

    def test_command_defers_execution(self):
        with patch("subprocess.run") as invoke:
            action = command("echo", "two words")
            invoke.assert_not_called()
            self.assertIs(action(), invoke.return_value)
            invoke.assert_called_once_with(("echo", "two words"), check=True)
