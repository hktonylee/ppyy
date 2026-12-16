import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from ppyy import command, run


class CommandTests(TestCase):
    def test_run_forwards_options(self):
        result = run(sys.executable, "-c", "print(42)", capture_output=True, text=True)
        self.assertEqual(result.stdout, "42\n")

    def test_run_checks_exit_status(self):
        with self.assertRaises(subprocess.CalledProcessError):
            run(sys.executable, "-c", "raise SystemExit(1)")

    def test_command_defers_execution(self):
        with patch("subprocess.run") as invoke:
            action = command("echo", "two words")
            invoke.assert_not_called()
            self.assertIs(action(), invoke.return_value)
            invoke.assert_called_once_with(("echo", "two words"), check=True)
