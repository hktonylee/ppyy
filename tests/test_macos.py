import plistlib
import subprocess
from unittest.mock import call, patch

import pytest

import ppyy


@pytest.fixture(autouse=True)
def isolated_tasks(monkeypatch):
    monkeypatch.setattr(ppyy._setup, "_setups", {})
    monkeypatch.setattr("sys.platform", "darwin")


def test_defaults_current_host():
    settings = {"Clicking": False, "Swipe": 2, "Name": "Mixed Case", "Dates": {"1": "M/d"}}
    task = ppyy.macos.defaults(
        "Gestures", section="Trackpad", domain="Example", current_host=True, settings=settings
    )
    spec = ppyy._setup._setups[task]
    assert spec.action == "apply"
    done, = spec.done_when
    with patch("subprocess.run") as run:
        run.return_value.returncode = 1
        assert not done()
        run.assert_called_once_with(
            ["defaults", "-currentHost", "export", "Example", "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        run.return_value.returncode = 0
        for change in ({"Clicking": 0}, {"Swipe": 1}, {"Dates": "bad"}, {"Dates": {}}):
            run.return_value.stdout = plistlib.dumps({**settings, **change})
            assert not done()
        run.return_value.stdout = plistlib.dumps(
            {**settings, "Dates": {"1": "M/d", "2": "M/d/y"}}
        )
        assert done()

    with patch("ppyy.macos.run") as write:
        task()
        prefix = ("defaults", "-currentHost", "write", "Example")
        assert write.call_args_list == [
            call(*prefix, "Clicking", "-bool", "false"),
            call(*prefix, "Swipe", "-int", "2"),
            call(*prefix, "Name", "-string", "Mixed Case"),
            call(*prefix, "Dates", "-dict-add", "1", "M/d"),
        ]


def test_defaults_platform_and_section():
    @ppyy.setup_section("Preferences")
    def preferences():
        return ppyy.macos.defaults("Updates", domain="App", settings={"Check": True})

    assert ppyy._setup._key(preferences) == "Preferences / Updates"
    with patch("sys.platform", "linux"), patch("subprocess.run") as run:
        with pytest.raises(ValueError, match="No eligible path"):
            ppyy.execute(preferences)
        run.assert_not_called()
    with patch("ppyy.macos.run") as write:
        preferences()
        write.assert_called_once_with("defaults", "write", "App", "Check", "-bool", "true")


def test_defaults_reject_unsupported_type():
    with pytest.raises(TypeError):
        ppyy.macos._arguments(1.5)
