import json
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

import ppyy
from ppyy import files, item, packages, platform


def test_item_restores_script_keys(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ppyy, "_setups", {})
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    calls = []
    item("empty", section="Empty")
    item("tool", section="Tools/Python", done=False, uv=lambda: calls.append("uv"))
    files.file_item(".rc", section="Config", copy=lambda: pytest.fail())
    item("installed", section="Tools", done=True, install=lambda: pytest.fail())
    state = tmp_path / "state"
    saved = {
        "__main__.Tools/Python / tool": "__main__.Tools/Python / tool.uv",
        "__main__.file:Config / .rc": "__main__.skip",
    }
    state.write_text(json.dumps(saved))
    ppyy.execute_interactively(state_path=state)
    assert calls == ["uv"]
    assert "Tools/Python / tool → uv" in capsys.readouterr().out
    assert json.loads(state.read_text()) == saved


def test_readable_state_round_trip(tmp_path):
    from ppyy._decisions import load, save

    path = tmp_path / "state"
    path.write_text(
        json.dumps(
            {
                "__main__.Basic / rg": "__main__.Basic / rg.cargo",
                "__main__.file:Shell / .rc": "__main__.skip",
                "rerun:__main__.Basic / fd": "__main__.Basic / fd.brew",
                "rerun:file:Shell / .rc.local": "Shell / .rc.local.link",
                "tools.task": "tools.__main__.action",
            }
        )
    )
    choices = load(path)
    save(path, choices)
    assert (
        path.read_text()
        == """{
  "Basic / rg": "cargo",
  "Shell / .rc": "skip",
  "tools.task": "tools.__main__.action"
}
"""
    )
    assert load(path) == choices


def test_platform(monkeypatch):
    monkeypatch.setattr("sys.platform", "darwin")
    assert platform.is_macos()
    assert not platform.is_linux()
    assert not platform.is_ubuntu()
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("platform.release", lambda: "5.15-Microsoft-WSL2")
    assert platform.is_wsl()
    assert platform.is_linux()
    read = Mock(side_effect=[OSError, 'ID=ubuntu\nVERSION_ID="22.04"\n# comment'])
    monkeypatch.setattr(Path, "read_text", read)
    assert platform.is_ubuntu(before="24.04")
    read.side_effect = OSError
    assert not platform.is_ubuntu()
    read.side_effect = None
    read.return_value = "ID=ubuntu"
    assert platform.is_ubuntu()


@pytest.mark.parametrize(
    "version, expected",
    [
        ("9.10", True),
        ("22.04", True),
        ("24.04", False),
        ("24.10", False),
        ("", False),
        ("unknown", False),
    ],
)
def test_ubuntu_before(monkeypatch, version, expected):
    release = {"ID": "ubuntu", "VERSION_ID": version}
    monkeypatch.setattr(platform, "_os_release", lambda: release)
    assert platform.is_ubuntu()
    assert platform.is_ubuntu(before="24.04") is expected
    release["ID"] = "debian"
    assert not platform.is_ubuntu(before="24.04")


def test_package_priority_and_commands(monkeypatch):
    register = Mock()
    run = Mock()
    monkeypatch.setattr(packages, "item", register)
    monkeypatch.setattr("subprocess.run", run)
    monkeypatch.setattr("shutil.which", lambda name: name == "alias")
    monkeypatch.setattr(platform, "is_macos", lambda: True)
    monkeypatch.setattr(platform, "is_ubuntu", lambda: False)
    packages.package(
        "tool,alias",
        section="CLI",
        brew="tool",
        cargo="tool",
        apt="tool",
        uv="--with=dep tool",
        cask="app",
        mise=Mock(),
        npm=Mock(),
    )
    options = register.call_args[1]
    assert options.pop("section") == "CLI"
    assert options.pop("done")
    assert list(options) == [
        "need",
        "action_needs",
        "cargo",
        "uv",
        "npm",
        "mise",
        "brew",
        "cask",
    ]
    run.assert_not_called()
    for method, args in (
        ("cargo", ("cargo", "install", "--", "tool")),
        ("uv", ("uv", "tool", "install", "--with=dep", "tool")),
        ("brew", ("brew", "install", "--no-ask", "--", "tool")),
        ("cask", ("brew", "install", "--no-ask", "--cask", "--", "app")),
    ):
        options[method]()
        run.assert_called_with(args, check=True)
    monkeypatch.setattr(platform, "is_macos", lambda: False)
    monkeypatch.setattr(platform, "is_ubuntu", lambda: True)
    packages.package("tool", section="CLI", brew="tool", apt="tool", cask="app")
    options = register.call_args[1]
    assert options.pop("section") == "CLI"
    assert not options["done"]
    assert list(options) == ["done", "need", "action_needs", "apt"]
    options["apt"]()
    run.assert_called_with(
        ("sudo", "apt-get", "install", "-y", "--", "tool"), check=True
    )


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    actions = {}

    def capture(label, *, section, **options):
        actions[label] = options

    monkeypatch.setattr(files, "item", capture)
    source = tmp_path / "source"
    source.write_text("sample")
    return files.Files(tmp_path, tmp_path), actions, source


def test_directories_and_links(catalog):
    plan, actions, source = catalog
    root = source.parent
    plan.directory("dir", 0o700, section="Config")
    plan.directory("dir/child", section="Config")
    plan.link(source, "dir/link", section="Config")
    plan.hardlink("source", "hard", section="Config")
    plan.directory("source", section="Config")
    assert set(actions) == {"dir", "dir/child", "dir/link", "hard"}
    actions["dir/child"]["mkdir"]()
    actions["dir/link"]["link"]()
    assert not (root / "dir").exists()
    actions["dir"]["mkdir"]()
    assert (root / "dir").stat().st_mode & 0o777 == 0o700
    for _ in range(2):
        actions["dir/link"]["link"]()
        actions["hard"]["hardlink"]()
    assert (root / "dir/link").is_symlink()
    assert (root / "hard").samefile(source)
    plan.link(source, "dir/link", section="Config")
    plan.hardlink(source, "hard", section="Config")
    assert actions["dir/link"]["done"]() and actions["hard"]["done"]()
    (root / "wrong").symlink_to("missing")
    plan.link(source, "wrong", section="Config")
    plan.hardlink(source, "dir", section="Config")
    assert "wrong" not in actions and actions["dir"]["done"] is False


@pytest.mark.parametrize("directory", [False, True])
def test_symlink_completion_is_live(tmp_path, monkeypatch, directory):
    monkeypatch.setattr(ppyy, "_setups", {})
    source = tmp_path / "source"
    source.mkdir() if directory else source.touch()
    target = tmp_path / "link"
    files.Files(tmp_path, tmp_path).link(source, "link", section="Config")
    task = next(task for task, spec in ppyy._setups.items() if spec.optional)
    (done,) = ppyy._setups[task].done_when
    assert not done()
    target.symlink_to("source")
    assert done()
    target.unlink()
    target.symlink_to("missing")
    assert not done()
    (tmp_path / "missing").touch()
    assert not done()


def test_link_conflicts_and_rollback(catalog):
    plan, actions, source = catalog
    target = source.parent / "target"
    target.write_text("original")
    plan.link(source, "target", section="Config")
    with pytest.raises(FileNotFoundError):
        files.replace_link(source.parent / "missing", target)
    assert target.read_text() == "original"
    actions["target"]["backup_and_link"]()
    assert target.samefile(source)
    assert target.with_name("target.bak").read_text() == "original"
    with pytest.raises(FileExistsError):
        files.replace_link(source, target)
    target.unlink()
    target.mkdir()
    plan.link(source, "target", section="Config")
    with pytest.raises(FileNotFoundError):
        files.replace_empty_dir(source.parent / "missing", target)
    assert target.is_dir()
    actions["target"]["replace_empty_dir"]()
    assert target.is_symlink()


def test_copy_sample(catalog, monkeypatch):
    plan, actions, source = catalog
    target = source.parent / "dir/config"
    plan.copy_sample(source, "dir/config", section="Config", private=True)
    copy = actions["dir/config"]["copy"]
    copy()
    assert not target.exists()
    actions["dir"]["mkdir"]()
    copy()
    assert target.stat().st_mode & 0o777 == 0o600
    assert target.read_text() == "sample"
    plan.copy_sample(source, "dir/config", section="Config")
    options = actions["dir/config"]
    assert options["done"]
    options["append"]()
    assert target.read_text() == "samplesample"
    options["replace"]()
    assert target.read_text() == "sample"
    run = Mock(side_effect=[subprocess.CompletedProcess([], code) for code in (1, 2)])
    monkeypatch.setattr("subprocess.run", run)
    options["diff"]()
    with pytest.raises(subprocess.CalledProcessError):
        options["diff"]()
    target.unlink()
    target.symlink_to(source)
    actions.clear()
    plan.copy_sample(source, "dir/config", section="Config")
    assert not actions


def test_file_edits(tmp_path):
    path = tmp_path / "dir/config"
    files.append_once(path, "skipped")
    assert not path.exists()
    path.parent.mkdir()
    files.append_once(path, "one")
    path.write_text("one")
    files.append_once(path, "two")
    files.append_once(path, "two")
    assert path.read_text() == "one\ntwo\n"
    path.write_text("marker")
    files.inject(path, "marker", "after")
    files.inject(path, "marker", "after")
    files.inject(path, "marker", "before", before=True)
    assert path.read_text() == "before\nmarker\nafter\n"
    with pytest.raises(ValueError, match="Missing"):
        files.inject(path, "unknown", "other")


def test_link_choices_switch_only_known_links(catalog):
    plan, actions, source = catalog
    target = source.parent / "config"
    other = source.parent / "other"
    choices = {"new": source, "old": "other"}
    plan.link(section="Tools", dst="config", choices=choices)
    assert not actions["config"]["done"]()
    actions["config"]["new"]()
    assert target.samefile(source)

    plan.link(section="Tools", dst="config", choices=choices)
    options = actions["config"]
    assert options["done"]()
    options["new"]()
    with pytest.raises(FileNotFoundError):
        options["old"]()
    assert target.samefile(source)
    other.write_text("old")
    options["old"]()
    assert target.samefile(other)
    with pytest.raises(FileExistsError):
        options["new"]()

    actions.clear()
    target.unlink()
    target.symlink_to("unknown")
    plan.link(section="Tools", dst="config", choices=choices)
    assert not actions and target.is_symlink()
    target.unlink()
    target.mkdir()
    plan.link(section="Tools", dst="config", choices=choices)
    assert not actions and target.is_dir()


def test_link_choices_backup(catalog):
    plan, actions, source = catalog
    target = source.parent / "config"
    target.write_text("local")
    plan.link(section="Tools", dst="config", choices={"new": source, "old": "other"})
    assert not actions["config"]["done"]()
    actions["config"]["backup_new"]()
    assert target.samefile(source)
    assert (source.parent / "config.bak").read_text() == "local"


def test_copy_choices(catalog):
    plan, actions, source = catalog
    target = source.parent / "dir/config"
    other = source.parent / "other"
    other.write_text("full")
    choices = {"minimal": "source", "full": other}
    plan.copy_sample(section="Tools", dst="dir/config", choices=choices, private=True)
    assert not actions["dir/config"]["done"]
    actions["dir"]["mkdir"]()
    actions["dir/config"]["minimal"]()
    assert target.read_bytes() == source.read_bytes()
    assert target.stat().st_mode & 0o777 == 0o600

    plan.copy_sample(section="Tools", dst="dir/config", choices=choices)
    assert actions["dir/config"]["done"]
    target.write_text("local")
    plan.copy_sample(section="Tools", dst="dir/config", choices=choices)
    assert not actions["dir/config"]["done"]
    other.unlink()
    with pytest.raises(FileNotFoundError):
        actions["dir/config"]["backup_full"]()
    assert target.read_text() == "local"
    other.write_text("full")
    actions["dir/config"]["backup_full"]()
    actions["dir/config"]["backup_full"]()
    assert target.read_text() == "full"
    assert target.with_name("config.bak").read_text() == "local"
    with pytest.raises(FileExistsError):
        actions["dir/config"]["backup_minimal"]()


def test_invalid_file_choices(catalog):
    plan, actions, source = catalog
    for method in (plan.link, plan.copy_sample):
        with pytest.raises(ValueError):
            method(section="Tools", dst="config")
        with pytest.raises(ValueError):
            method(section="Tools", src=source, dst="config", choices={"a": source})
        with pytest.raises(ValueError):
            method(section="Tools", dst="config", choices={})
        with pytest.raises(ValueError):
            method(section="Tools", dst="config", choices={"skip": source})
    with pytest.raises(ValueError):
        plan.link(section="Tools", dst="config", hard=True, choices={"a": source})
    assert not actions
