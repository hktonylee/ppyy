import os
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch

from ppyy import (
    checks,
    command,
    commands,
    is_command_existed,
    run,
    run_powershell,
    run_shell,
)


def test_command_aliases():
    assert commands.run is run
    assert commands.run_shell is run_shell
    assert commands.run_powershell is run_powershell
    assert commands.command is command
    assert checks.command_exists is is_command_existed


def test_command_exists_checks_current_path(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    installed = checks.command_exists("uv")
    assert not installed()
    executable = tmp_path / "uv"
    executable.touch(mode=0o600)
    assert not installed()
    executable.chmod(0o700)
    assert installed()
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert not installed()


class CommandTests(TestCase):
    def test_run_forwards_options(self):
        result = run(sys.executable, "-c", "print(42)", capture_output=True, text=True)
        self.assertEqual(result.stdout, "42\n")

    @patch("ppyy._commands.sys.version_info", (3, 6))
    def test_legacy_subprocess_options(self):
        result = run(sys.executable, "-c", "print(42)", capture_output=True, text=True)
        self.assertEqual(result.stdout, "42\n")
        with patch("subprocess.run") as invoke:
            run("echo")
            invoke.assert_called_once_with(("echo",), check=True)
        with self.assertRaises(ValueError):
            run("echo", capture_output=True, stdout=subprocess.PIPE)

    @patch("ppyy._commands.sys.version_info", (3, 10))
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

    def test_shell_path_export_is_opt_in(self):
        with patch("ppyy._commands._shell_path") as probe:
            run_shell("true")
            probe.assert_not_called()

    @patch.dict(os.environ, PATH="/process:/bin:/usr/bin", SHELL="/bin/zsh")
    def test_export_new_shell_paths(self):
        before = subprocess.CompletedProcess([], 0, b"startup\0/tmp:/bin:/usr/bin\0")
        after = subprocess.CompletedProcess(
            [], 0, b"startup\0/tmp:/bin:/var:/var:relative:/usr/bin\0trailer"
        )
        result = subprocess.CompletedProcess([], 0, b"installed")
        with patch("subprocess.run", side_effect=[before, result, after]) as invoke:
            self.assertIs(run_shell("install", export_path=True), result)
        self.assertEqual(invoke.call_args_list[0][0][0][:2], ("/bin/zsh", "-lic"))
        self.assertEqual(os.environ["PATH"], "/process:/bin:/var:/usr/bin")

    @patch.dict(os.environ, PATH="/bin")
    def test_shell_path_probe_failure(self):
        valid = subprocess.CompletedProcess([], 0, b"\0/bin\0")
        invalid = subprocess.CompletedProcess([], 0, b"no path")
        timeout = subprocess.TimeoutExpired("shell", 10)
        result = subprocess.CompletedProcess([], 0)
        for responses in (
            [timeout, result],
            [invalid, result],
            [valid, result, FileNotFoundError()],
            [valid, result, valid],
        ):
            with patch("subprocess.run", side_effect=responses):
                self.assertIs(run_shell("true", export_path=True), result)
            self.assertEqual(os.environ["PATH"], "/bin")

    def test_failed_script_skips_second_probe(self):
        with patch("ppyy._commands._shell_path", return_value=[]) as probe:
            with self.assertRaises(subprocess.CalledProcessError):
                run_shell("exit 3", export_path=True)
            probe.assert_called_once_with()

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
